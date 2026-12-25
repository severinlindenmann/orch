"""Turn validated counts into plain, local overview rows without record identifiers."""

import json
import re
from datetime import datetime, timedelta
from importlib import resources

from jsonschema import Draft202012Validator, FormatChecker

from .look import needs_look

SCHEMA = json.loads(resources.files("orch_insights").joinpath("answer.schema.json").read_text())
FORMATS = FormatChecker()


@FORMATS.checks("date-time", raises=(ValueError, TypeError))
def _timestamp(value):
    """Validate timestamps without optional format-checker dependencies."""
    if not isinstance(value, str):
        return True
    return "T" in value and value.endswith("Z") and datetime.fromisoformat(value).tzinfo is not None


VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FORMATS)
TABS = {"skill": "skills", "mcp": "connections", "key": "keys"}
SOURCES = {
    "workspace": "This workspace",
    "admin": "Shared by your admin",
    "builtin": "Built in",
    "marketplace": "From the marketplace",
    "harness": "From your helper tool's settings",
}
LABELS = {
    "working": "Working well",
    "look": "Needs a look",
    "idle": "Not used",
    "new": "New",
    "unknown": "Can't tell yet",
}
ERROR = "Insights could not read the workspace record."
PARTIAL = "Some of the times helpers worked could not be read, numbers may be low."


def _keep(entries, allowed):
    """Copy whitelisted fields of dict entries; anything else (a key value, say) is never read."""
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        return entries
    return [{k: v for k, v in entry.items() if k in allowed} for entry in entries]


def _base_name(command):
    """Program base name only: never arguments or folders."""
    if not isinstance(command, str):
        return command
    first = (command.split() or [""])[0]
    return first.replace("\\", "/").rsplit("/", 1)[-1]


def _host(address):
    """Host only: never scheme, credentials, path or query."""
    if not isinstance(address, str):
        return address
    return re.split(r"[/?#]", address.split("://")[-1])[0].rsplit("@", 1)[-1].lower()


def _clean_inventory(inventory):
    if not isinstance(inventory, dict):
        return inventory
    shapes = SCHEMA["properties"]["inventory"]["properties"]
    clean = {**inventory}
    for tab in ("skills", "connections", "keys"):
        if tab in clean:
            clean[tab] = _keep(clean[tab], shapes[tab]["items"]["properties"])
    if isinstance(clean.get("connections"), list):
        clean["connections"] = [_clean_connection(entry) for entry in clean["connections"]]
    return clean


def _clean_connection(entry):
    if not isinstance(entry, dict):
        return entry
    entry = {**entry}
    if "command" in entry:
        entry["command"] = _base_name(entry["command"])
    if "host" in entry:
        entry["host"] = _host(entry["host"])
    return entry


def validated(counts):
    """Validate the complete answer; discard unexpected item and inventory fields, including key values."""
    if not isinstance(counts, dict) or not isinstance(counts.get("items"), list):
        return None
    allowed = SCHEMA["properties"]["items"]["items"]["properties"]
    if not all(isinstance(item, dict) for item in counts["items"]):
        return None
    # a field a newer orch added is left out, never a reason to show nothing (ORCH-3487); known ones stay strict
    clean = {k: v for k, v in counts.items() if k in SCHEMA["properties"]}
    clean["items"] = _keep(counts["items"], allowed)
    if "inventory" in counts:
        clean["inventory"] = _clean_inventory(counts["inventory"])
    if not VALIDATOR.is_valid(clean):
        return None
    for item in clean["items"]:
        if item["runs"]["used"] > item["runs"]["of"]:
            return None
        if sum(item[k] for k in ("ok", "failed", "refused", "unknown")) != item["uses"]:
            return None
    return clean


def _health(item, generated):
    if item["seen"] == "unknown":
        return "unknown"
    if item["seen"] == "not_seen":
        return "idle"
    if needs_look(item["kind"], item["uses"], item["failed"], item["refused"]):
        return "look"
    if item["first_seen"]:
        age = datetime.fromisoformat(generated) - datetime.fromisoformat(item["first_seen"])
        if timedelta(0) <= age <= timedelta(days=7):
            return "new"
    return "working"


# ORCH-3487: words a name writes in its own way ("openai-api-credit" is "OpenAI API credit", not "Openai api credit")
_WORDS = {
    "api": "API", "openai": "OpenAI", "github": "GitHub", "gitlab": "GitLab", "ux": "UX", "ui": "UI", "vm": "VM",
    "mcp": "MCP", "ai": "AI", "pdf": "PDF", "csv": "CSV", "json": "JSON", "url": "URL", "ios": "iOS", "sql": "SQL",
    "orch": "orch", "html": "HTML", "css": "CSS", "llm": "LLM", "ci": "CI", "pr": "PR", "aws": "AWS", "gcp": "GCP", "macos": "macOS",
}  # fmt: skip


# E2E r12 #23: orch's own skills by the plain name of what they belong to ("Orch diagnose" read as jargon)
_ORCH_SKILLS = {
    "orch": "Tickets", "orch-diagnose": "Finding problems", "orch-automation": "Automation", "orch-browse": "Browser",
    "orch-dashboard": "Dashboard", "orch-factory": "Factory", "orch-files": "Files", "orch-focus": "Live",
    "orch-insights": "Insights", "orch-lessons": "Lessons", "orch-monitor": "Monitor", "orch-personal": "Personal",
    "orch-publish": "Publish", "orch-pull-requests": "Pull requests", "orch-relay": "Relay",
    "orch-services": "Services", "orch-sheets": "Sheets", "orch-skills": "Skills", "orch-sync": "Backup",
    "orch-usage": "Usage", "orch-github": "GitHub",
}  # fmt: skip


def _name(item, inventory):
    if item["kind"] == "key":
        return item["name"]
    if item["kind"] == "mcp" and inventory.get("label"):
        return inventory["label"]
    if item["kind"] == "skill" and item["name"] in _ORCH_SKILLS:
        return _ORCH_SKILLS[item["name"]]
    words = item["name"].replace("-", " ").replace("_", " ").split(" ")
    name = " ".join(_WORDS.get(w.lower(), w) for w in words)
    return name if words[0].lower() in _WORDS else name[:1].upper() + name[1:]  # "iOS build", not "IOS build"


def _row(item, inventory, generated):
    health = _health(item, generated)
    runs = item["runs"]
    unseen = runs["unseen"]
    return {
        "name": _name(item, inventory),
        "source": SOURCES.get(item["source"], "Other"),
        "health": health,
        "label": LABELS[health],
        "uses": None if health == "unknown" else item["uses"],
        "numbers": "Can't tell yet"
        if health == "unknown"
        else f"{runs['used']} of the {runs['of']} times helpers worked",
        "runs_used": None if health == "unknown" else runs["used"],
        "runs_of": None if health == "unknown" else runs["of"],
        "unseen": f"Can't tell for {unseen} of the times helpers worked" if unseen else None,
        "detail": "Not used in 30 days" if health == "idle" else "",
    }


def _inventory(counts):
    """One entry per name: the one in use wins over a shadowed one of another source."""
    found = {}
    for kind, tab in TABS.items():
        for item in counts["inventory"][tab]:
            if (kind, item["name"]) not in found or not item.get("shadowed"):
                found[(kind, item["name"])] = item
    return found


_SUMMED = ("uses", "ok", "failed", "refused", "unknown")
_SEEN = ("yes", "not_seen", "unknown")  # the first one any action has wins


def _versions(rows):
    merged = {}
    for row in rows:
        for v in row.get("versions") or []:
            got = merged.setdefault(v["version"], {**v, "uses": 0, "ok": 0, "failed": 0})
            for k in ("uses", "ok", "failed"):
                got[k] += v[k]
            got["first_seen"] = min(got["first_seen"], v["first_seen"], key=datetime.fromisoformat)
    return sorted(merged.values(), key=lambda v: datetime.fromisoformat(v["first_seen"]))


def _merge(rows, inventory):
    """ORCH-3805: one entry per (kind, name) from its rows of every action (each MCP tool; a skill's Skill tool
    and its SKILL.md read). Counts add up; runs and tickets take the largest, so no run union is invented."""
    if len(rows) == 1:
        return rows[0]
    # the place the person sees in the inventory names the row, never the order the counts came in
    place = inventory.get("source")
    item = dict(next((row for row in rows if row["source"] == place), rows[0]))
    for k in _SUMMED:
        item[k] = sum(row.get(k, 0) for row in rows)
    item["seen"] = next(s for s in _SEEN if any(row["seen"] == s for row in rows))
    firsts = [row["first_seen"] for row in rows if row.get("first_seen")]
    lasts = [row["last_seen"] for row in rows if row.get("last_seen")]
    item["first_seen"] = min(firsts, key=datetime.fromisoformat) if firsts else None
    item["last_seen"] = max(lasts, key=datetime.fromisoformat) if lasts else None
    of = max(row["runs"]["of"] for row in rows)
    item["runs"] = {
        "used": max(row["runs"]["used"] for row in rows),
        "of": of,
        "unseen": min(row["runs"]["unseen"] for row in rows),
    }
    item["action"] = None
    item["versions"] = _versions(rows)
    tickets = [row["tickets"] for row in rows if row.get("tickets")]
    if tickets:
        item["tickets"] = {k: max(t[k] for t in tickets) for k in ("done", "sent_back", "open")}
    return item


def _entries(counts, inventory):
    grouped, seen = {}, set()
    for item in counts["items"]:
        if item["kind"] not in TABS:
            continue
        one = (item["kind"], item["name"], item["source"], item.get("action"))
        if one in seen:  # the counting gives one row per action; a repeat is not a second use
            continue
        seen.add(one)
        grouped.setdefault((item["kind"], item["name"]), []).append(item)
    entries = {key: _merge(rows, inventory.get(key, {})) for key, rows in grouped.items()}
    for key, item in inventory.items():
        entries.setdefault(
            key,
            {
                "kind": key[0],
                "name": key[1],
                "source": item["source"],
                "seen": "unknown",
                "uses": 0,
                "failed": 0,
                "refused": 0,
                "first_seen": None,
                "runs": {"used": 0, "of": 0, "unseen": counts["runs"]},
            },
        )
    return entries


def _cards(entries, rows):
    skills, refusals, idle = [], [], []
    for key, item in entries.items():
        row = rows[key]
        kind = "connection" if key[0] == "mcp" else key[0]
        card = {"kind": kind, "button": "Look", "tone": "warn", "target": row["name"]}
        if kind == "skill" and row["health"] == "look":
            skills.append(
                {
                    **card,
                    "title": f"{row['name']} needs a look",
                    # one count per card (E2E r12 #23): "0 refused" said nothing
                    "text": f"{item['failed']} of {item['uses']} uses failed"
                    + (f"; {item['refused']} refused." if item["refused"] else "."),
                }
            )
        elif kind in ("connection", "key") and item["refused"] and row["health"] == "look":
            n = item["refused"]
            times = "time" if n == 1 else "times"
            refusals.append(
                {
                    **card,
                    "title": f"{row['name']} said “not allowed” {n} {times}",
                    "text": f"Check what this {'key' if kind == 'key' else 'service'} is allowed to do.",
                }
            )
        if kind == "key" and row["health"] == "idle":
            idle.append(row["name"])
    cards = skills + refusals
    if idle:
        cards.append(
            {
                "kind": "key",
                "title": f"{len(idle)} {'key' if len(idle) == 1 else 'keys'} not used in 30 days",
                "text": "Review whether these keys are still needed.",
                "button": "Look",
                "tone": "info",
                "target": idle[0],
            }
        )
    return cards[:3]


def order(row):
    """Problems first, then the most used, then by name."""
    return (row["health"] != "look", -(row["uses"] or 0), row["name"])


def prepare(counts):
    """Validated counts with one entry and row per visible item, or the fail-closed error answer."""
    counts = validated(counts)
    if counts is None:
        return {"error": ERROR, "complete": False}
    partial = not counts["complete"] or bool(counts["unavailable"])
    if partial and not only_pending(counts):
        return {"error": PARTIAL, "complete": False}
    inventory = _inventory(counts)
    entries = _entries(counts, inventory)
    rows = {key: _row(item, inventory.get(key, {}), counts["generated_at"]) for key, item in entries.items()}
    return {
        "counts": counts, "inventory": inventory, "entries": entries, "rows": rows,
        "partial": PARTIAL if partial else None,
    }  # fmt: skip


def only_pending(counts):
    """ORCH-3657: every problem is lines a run still has to write (it writes them itself; orch writes those of a
    run that ended at the next read). The lines that were read are genuine, so the numbers show, with the
    'may be low' line; anything else that could not be read still shows nothing (fail closed)."""
    problems = counts["unavailable"]
    return bool(problems) and all(p["status"] == "ok" and p["reason"] == "pending" for p in problems)


def lost_view(counts):
    """ORCH-189: helper actions that were not recorded in the window; the page says the counts are too low."""
    lost = counts.get("lost") if isinstance(counts, dict) else None
    n = lost.get("lines") if isinstance(lost, dict) else 0
    if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
        return None
    first, last = lost.get("first"), lost.get("last")
    if _real_day(first) and _real_day(last) and first <= last:
        # ORCH-3487: name the days, so an old loss is not read as one still going on
        when = f"on {_day_name(first)}" if first == last else f"from {_day_name(first)} to {_day_name(last)}"
    else:
        when = "in the last 30 days"
    return {
        "lines": n,
        "text": f"{n:,} helper actions {when} were not recorded, so the counts on this page are too low. They cannot be added back. If the number keeps growing, press Report a problem.",
    }


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _real_day(day):
    try:
        return isinstance(day, str) and bool(_DAY.fullmatch(day)) and bool(datetime.strptime(day, "%Y-%m-%d"))
    except ValueError:
        return False


def _day_name(day):
    return f"{int(day[8:10])} {_MONTHS[int(day[5:7]) - 1]}"


def _started(counts):
    """Runs orch started (ORCH-966); 0 when the answer does not carry it (an older orch)."""
    n = counts.get("started")
    return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0


_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def days_view(counts):
    """ORCH-3487: runs per day for the Work over time chart, oldest first; [] when the answer has none (an older
    orch) or any entry is not a plain day and count, so the page says it cannot draw it rather than a wrong bar."""
    days = counts.get("days") if isinstance(counts, dict) else None
    if not isinstance(days, list):
        return []
    out = []
    for d in days[-366:]:
        if not isinstance(d, dict):
            return []
        n = d.get("runs")
        if (
            not (isinstance(d.get("day"), str) and _DAY.fullmatch(d["day"]))
            or not isinstance(n, int)
            or isinstance(n, bool)
            or n < 0
        ):
            return []
        out.append({"day": d["day"], "runs": n})
    return out


def build_overview(counts) -> dict:
    """Fail closed: unavailable and partial answers contain no apparent zero totals or rows."""
    ready = prepare(counts)
    if "error" in ready:
        return ready
    counts, entries, rows = ready["counts"], ready["entries"], ready["rows"]
    # Rows live in the lists (/api/list/<tab>); the overview keeps the tab counts and the cards.
    tabs = {tab: {"count": sum(key[0] == kind for key in rows)} for kind, tab in TABS.items()}
    # The connected services are measured only when the counts carry their list. Without it the count holds only
    # the services a helper happened to use, and the page says "Not measured yet" instead of a false 0 (ORCH-72).
    tabs["connections"]["known"] = bool(counts["inventory"]["connections"])
    cards = _cards(entries, rows)
    sharing = counts["sharing"]["counts"] == "on"
    return {
        "window": "last 30 days",
        "runs": counts["runs"],
        "days": days_view(counts),
        "started": _started(counts),
        "tickets": counts["tickets"],
        "complete": ready["partial"] is None,
        "partial": ready["partial"],
        "since": counts["since"],
        "sharing": {"on": sharing, "chip": "Sharing counts with your admin" if sharing else None},
        "needs": cards,
        "empty_needs": "All good this month." if not cards else None,
        "tabs": tabs,
        "first_day": counts["runs"] == 0 and not any(item["uses"] for item in counts["items"]),
        "lost": lost_view(counts),
    }


FLAKY_AT = 3  # one check run again this many times in the window: it keeps failing, so the page says so


def retries_view(data):
    """Checks orch ran once more after a timeout or network error (`orch github retries --json`), for the
    page's banner; None when there is nothing to say or the answer is not the expected shape."""
    if not isinstance(data, dict) or not isinstance(data.get("checks"), list):
        return None
    total = data.get("total")
    if not isinstance(total, int) or isinstance(total, bool) or total <= 0:
        return None
    rows = [
        c
        for c in data["checks"]
        if isinstance(c, dict) and isinstance(c.get("check"), str) and isinstance(c.get("count"), int)
    ]
    if not rows:
        return None
    top = rows[0]
    flaky = top["count"] >= FLAKY_AT
    # E2E r12 #23: one count per card (the title's), and the check named as a check, not a bare lower-case word
    if top["count"] >= total:
        most = f"All of them: the check “{top['check']}”"
    elif top["count"] * 2 > total:
        most = f"Most of them: the check “{top['check']}”"
    else:
        most = f"Most often the check “{top['check']}”"
    return {
        "title": f"Checks were run again {total} {'time' if total == 1 else 'times'} this month",
        "text": (
            f"{most}, after a timeout or network error." + (" It keeps failing: look at it." if flaky else "")
        )[:300],
        "tone": "warn" if flaky else "info",
    }
