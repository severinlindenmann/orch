"""The counts of `orch record counts` as plain rows for the Work part: validated, without record identifiers."""

import json
import re
from datetime import datetime, timedelta
from importlib import resources

from jsonschema import Draft202012Validator, FormatChecker

from orch.needslook import needs_look

SCHEMA = json.loads(resources.files("orch_usage").joinpath("counts-answer.schema.json").read_text())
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
    "harness": "From your agent tool's settings",
}
LABELS = {
    "working": "Working well",
    "look": "Needs a look",
    "idle": "Not used",
    "new": "New",
    "unknown": "Can't tell yet",
}
ERROR = "Usage could not read what your helpers did."
PARTIAL = "Some of the times helpers worked could not be read, so the numbers may be low."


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


def _trouble(item):
    """Why a row needs a look, in one line: "Failed 2 of 6 times", "Refused 1 of 4 times"."""
    of = f"of {item['uses']} times"
    parts = [f"{n} {of}" for n in (item["failed"], item["refused"]) if n]
    words = [w for w, n in (("Failed", item["failed"]), ("Refused", item["refused"])) if n]
    return ", ".join(f"{w if i == 0 else w.lower()} {p}" for i, (w, p) in enumerate(zip(words, parts)))


def _row(item, inventory, generated):
    health = _health(item, generated)
    return {
        "name": _name(item, inventory),
        "from": SOURCES.get(item["source"], "Other"),
        "health": health,
        "state": LABELS[health],
        "uses": None if health == "unknown" else item["uses"],
        "last_seen": item.get("last_seen") if item["seen"] == "yes" else None,
        "note": _trouble(item) if health == "look" else "",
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
        "text": f"{n:,} helper actions {when} were not recorded, so the counts here are too low. They cannot be added back. If the number keeps growing, press Report a problem.",
    }


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _real_day(day):
    try:
        return isinstance(day, str) and bool(_DAY.fullmatch(day)) and bool(datetime.strptime(day, "%Y-%m-%d"))
    except ValueError:
        return False


def _day_name(day):
    return f"{int(day[8:10])} {_MONTHS[int(day[5:7]) - 1]}"


