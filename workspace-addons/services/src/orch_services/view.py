"""`orch services view`: the Services page (orch.addon-view/1), list and panel as in the mockup (layout C).

A failing service nothing is known to depend on (W-054 A, owner 28 Nov) offers Restart on its row and Restart or
Remove in its question; Stop stays in its panel. Home hears of a failing service only when work depends on it
(`needs.py`).

One `split` block with every managed service (state, the work that depends on it (said as not known while it fails
and none is written down), starts by itself, made by, health, the last log lines masked), a second group "Found on
this computer" when there are found items, and a footnote to Automation. A failing service's question says the
affected work first, then the count and the suggested answer, whose button comes first; a service that ran fine again
after it kept stopping is said in the notice for an hour, only after a fresh check. The dashboard draws the block; every button sends `addon.act <verb> -- <service id>`.

`found` (filled by the Found list): [{"id", "name", "what"?, "since"? (RFC 3339 UTC)}]; an empty list adds nothing."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import store

LOG_LINES = 100  # the page shows the last 6 and Open log shows all of these (ORCH-639)
WORD = {"running": "Running", "stopped": "Stopped", "failing": "Failing", "unknown": "Unknown"}
TONE = {"running": "good", "stopped": "neutral", "failing": "bad", "unknown": "neutral"}
AUTO_WORDS = {
    True: "Yes, after this computer restarts",
    False: "Only after a crash, not after this computer restarts",
}
IMPORTANT_WORDS = {True: "Yes, Stop asks first", False: "No"}
TICKET_ID = re.compile(r"t_[a-z0-9]{6,16}")


def _plain(text: str, n: int = 200) -> str:
    """Page text is plain: no angle brackets, no control characters, at most n characters."""
    t = re.sub(r"[\x00-\x1f\x7f]", " ", str(text)).replace("<", "‹").replace(">", "›").strip()
    return t if len(t) <= n else t[: n - 1] + "…"


def _when(stamp: str | None, now: datetime | None = None) -> str | None:
    """'today 07:58', 'yesterday 22:40' or 'Mon 16 Nov, 09:12' in this computer's local time."""
    if not stamp:
        return None
    try:
        t = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).astimezone()
    except ValueError:
        return None
    today = (now or datetime.now(UTC)).astimezone().date()
    hm = t.strftime("%H:%M")
    if t.date() == today:
        return f"today {hm}"
    if t.date() == today - timedelta(days=1):
        return f"yesterday {hm}"
    return f"{t.strftime('%a')} {t.day} {t.strftime('%b')}, {hm}"


def _act(verb: str, sid: str) -> dict:
    return {"op": "addon.act", "args": {"verb": verb, "target": sid}}


def _btn(label: str, verb: str, sid: str) -> dict:
    return {"label": label, "action": _act(verb, sid)}


def _stop(r: dict, name: str, depends: list[str]) -> dict:
    """Stop, and for a job marked important the one question before it stops (ORCH-641): no typed word."""
    b = _btn("Stop", "stop", r["id"])
    if r.get("important"):
        lines = ["It is marked important: you rely on it."]
        if depends:
            lines.append(_plain("These stop working: " + ", ".join(depends) + "."))
        lines.append("It stays stopped until you start it again.")
        b["confirm"] = {"title": _plain(f"Stop {name}?", 80), "lines": lines, "keep": "Keep it running"}
    return b


def _ticket_id(root: Path, key: str) -> str | None:
    """The ticket id behind a ticket key (DM1-12 -> t_...), so Made by links to the ticket."""
    if TICKET_ID.fullmatch(key):
        return key
    try:
        from orch import tickets

        tid = tickets.resolve(root, key)
    except Exception:  # noqa: BLE001 - a ticket that is gone keeps its plain key
        return None
    return tid if isinstance(tid, str) and TICKET_ID.fullmatch(tid) else None


def _made_by(root: Path, made: object) -> dict:
    made = made if isinstance(made, dict) else {}
    if isinstance(made.get("ticket"), str):
        fact = {"label": "Made by", "value": _plain(made["ticket"], 40)}
        tid = _ticket_id(root, made["ticket"])
        if tid:
            fact["link"] = tid
        return fact
    if isinstance(made.get("addon"), str):
        return {"label": "Made by", "value": _plain(made["addon"].capitalize() + " add-on", 60)}
    if made.get("found"):
        return {"label": "Made by", "value": "Found, now managed"}
    return {"label": "Made by", "value": "Added by hand"}


def _adopted(r: dict) -> bool:
    made = r.get("made_by")
    return isinstance(made, dict) and bool(made.get("found"))


def _log(root: Path, r: dict) -> list[str]:
    """The last log lines, masked; an adopted job's own log (its plist log or journal), as orch services log shows."""
    from .cli import _log_lines, _workspace_id_or_none, tail_masked

    try:
        if _adopted(r):
            lines = _log_lines(root, store.get(root, r["id"]), LOG_LINES * 2)  # blank lines are dropped below
        else:
            log = store.read_log_path(root, r["id"], _workspace_id_or_none(root))
            lines = tail_masked(root, log, LOG_LINES * 2)
    except (store.Refused, OSError):  # a log this person may not read: no lines, the page stays
        return []
    return [_plain(ln) for ln in lines if ln.strip()][-LOG_LINES:]


def _empty_log(root: Path, r: dict) -> str:
    from .cli import no_log_text

    try:
        rec = store.get(root, r["id"])
    except store.Refused:
        rec = {"id": r["id"], "name": r["name"]}
    # one text with `orch services log` (ORCH-5664); the row's name, as everywhere on the page
    return no_log_text({**rec, "name": r["name"]}, r.get("state") == "failing", page=True)


def _remove_lines(r: dict, depends: list[str]) -> list[str]:
    if _adopted(r):  # remove only forgets an adopted job (cli.cmd_simple): say that, not "it stops now"
        return [
            "orch stops managing it and it leaves this list.",
            "The job itself is left as it is on this computer.",
        ]
    stopped = r["state"] == "stopped"
    lines = [
        "It stays stopped and leaves this list." if stopped else "It stops now and leaves this list.",
        "It will not start by itself again.",
        "Its log stays on this computer.",
    ]
    if depends:
        lines.append(_plain("These stop working: " + ", ".join(depends) + "."))
    made = r.get("made_by")
    if isinstance(made, dict) and isinstance(made.get("ticket"), str):
        lines.append(_plain(f"Ticket {made['ticket']} and its files stay as they are."))
    else:
        lines.append("Its files on this computer stay as they are.")
    return lines


def _alone(r: dict, depends: list[str]) -> bool:
    """A failing service nothing relies on: no `depends` line and not marked important."""
    return r.get("state") == "failing" and not depends and not r.get("important")


def _address(r: dict) -> str | None:
    """http://127.0.0.1:<port> for a service with a port (the address its health check asks), else None."""
    port = r.get("port")
    if isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535:
        return f"http://127.0.0.1:{port}"
    return None


def _service_item(root: Path, r: dict) -> dict:
    sid, name, state = r["id"], _plain(r["name"], 80), r["state"]
    word, tone = WORD.get(state, "Stopped"), TONE.get(state, "neutral")
    if state == "running" and isinstance(r.get("health"), dict) and r["health"].get("starting"):
        word, tone = "Starting…", "neutral"  # just started and not answering yet: not a failure (ORCH-639)
    since = _when(r.get("since"))
    stopped = state == "stopped"
    h = r.get("health")
    # alive but not answering on its address: a hung job must not look healthy in the list (ORCH-641)
    hung = state == "running" and isinstance(h, dict) and h.get("ok") is False
    list_state = {"label": "Not answering", "tone": "warn"} if hung else {"label": word, "tone": tone}
    depends = [_plain(d, 80) for d in r.get("depends") or [] if isinstance(d, str) and d.strip()][:6]
    # W-054 A (owner, 28 Nov): a failing service nothing is known to depend on offers Restart on its row, never Stop
    # as the one thing to do; Stop stays in its panel, and Remove is the panel's own button. One marked important is
    # relied on by the person: it keeps Stop with its one question (ORCH-641).
    alone = _alone(r, depends)
    restart = _btn("Restart", "restart", sid)
    unknown = state == "unknown"  # running or not is not known, and no button could reach it
    main = _btn("Start", "start", sid) if stopped else restart if alone else _stop(r, name, depends)
    auto, important = bool(r.get("auto")), bool(r.get("important"))
    facts: list[dict] = [
        {"label": "State", "value": f"{word} since {since}" if since and not unknown else word, "tone": tone},
    ]
    if depends:  # the effect comes before the switches, the health check and the log
        facts.append({"label": "Depends on it", "value": _plain(", ".join(depends))})
    elif state == "failing":
        facts.append({"label": "Depends on it", "value": "Not known"})
    back = r.get("recovered")
    if isinstance(back, dict) and _when(back.get("since")):
        facts.append(
            {
                "label": "Last problem",
                "value": f"Kept stopping, runs fine since {_when(back['since'])}",
                "tone": "good",
            }
        )
    facts += [
        {
            "label": "Starts by itself",
            "value": AUTO_WORDS[auto],
            "switch": {
                "on": auto,
                "label": _plain(f"Starts by itself: {name}", 60),
                "action": _act("auto-off" if auto else "auto-on", sid),
            },
        },
        {
            "label": "Important",
            "value": IMPORTANT_WORDS[important],
            "switch": {
                "on": important,
                "label": _plain(f"Important: {name}", 60),
                "action": _act("important-off" if important else "important-on", sid),
            },
        },
        _made_by(root, r.get("made_by")),
    ]
    address = _address(r)
    if address:
        # the app's own address on this computer; a link only while it runs (a stopped one has nothing to open)
        facts.append(
            {"label": "Address", "value": address, **({"link": address} if state == "running" else {})}
        )
    health = r.get("health")
    if isinstance(health, dict) and isinstance(health.get("text"), str) and health["text"].strip():
        facts.append(
            {
                "label": "Health check",
                "value": _plain(health["text"]),
                "tone": "neutral"
                if stopped or unknown or health.get("starting")
                else ("good" if health.get("ok") else "bad"),
            }
        )
    item: dict = {
        "id": sid,
        "title": name,
        "state": list_state,
        **({} if unknown else {"action": main}),
        "panel": {
            "buttons": []
            if unknown
            else [main]
            if stopped
            else [restart, _stop(r, name, depends)]
            if alone
            else [main, restart],
            "facts": facts,
            "log": {"lines": _log(root, r), "empty": _plain(_empty_log(root, r))},
            "danger": {
                "label": "Remove",
                "note": "Remove takes it off this list for good.",
                "action": _act("remove", sid),
                "confirm": {
                    "title": _plain(f"Remove {name}?", 80),
                    "lines": _remove_lines(r, depends),
                    "keep": "Keep it",
                },
            },
        },
    }
    question = _question(root, r)
    if question:
        item["question"] = question
    return item


def _question(root: Path, r: dict) -> dict | None:
    """The open question of a failing service, pinned on top of the page as in the mockup: Restart and Stop act
    right away (the next check takes the ticket question back), Look into it opens the ticket that holds it."""
    q = r.get("question")
    if r.get("state") != "failing" or not isinstance(q, dict) or not isinstance(q.get("title"), str):
        return None
    sid = r["id"]
    depends = [_plain(d, 80) for d in r.get("depends") or [] if isinstance(d, str) and d.strip()][:6]
    name = _plain(r["name"], 80)
    if not _alone(r, depends):
        second = _stop(r, name, depends)
    else:  # W-054 A: nothing is known to depend on it: Restart or Remove (Stop stays in the panel below)
        second = {
            **_btn("Remove", "remove", sid),
            "confirm": {
                "title": _plain(f"Remove {name}?", 80),
                "lines": _remove_lines(r, depends),
                "keep": "Keep it",
            },
        }
    buttons = [_btn("Restart", "restart", sid), second]
    tid = _ticket_id(root, q["ticket"]) if isinstance(q.get("ticket"), str) else None
    if tid:
        buttons.append({"label": "Look into it", "link": tid})
    # the suggested answer of the ticket question is the first (filled) button; Stop is never first
    if q.get("suggested") == "Look into it" and tid:
        buttons = [buttons[-1], *buttons[:-1]]
    out = {"title": _plain(q["title"], 80), "buttons": buttons}
    if isinstance(q.get("text"), str) and q["text"].strip():
        out["text"] = _plain(q["text"])
    return out


def _found_item(f: dict) -> dict | None:
    sid, name = f.get("id"), f.get("name")
    if not (isinstance(sid, str) and 0 < len(sid) <= 200 and isinstance(name, str) and name.strip()):
        return None
    # Found ids keep the platform's label (often with capitals); the page takes only a plain id, so the item gets
    # a stable one of its own. Manage with orch sends that id (the page only draws a button aimed at its own item)
    # and adopt finds the real job from it (found.get).
    from .found import page_id

    vid = page_id(sid)
    running = f.get("running") is not False  # older found lists had no running flag: they listed running jobs
    since = _when(f.get("since")) if running else None
    word = "Running" if running else "Stopped"
    facts = [{"label": "Found", "value": (f"{word} since {since}" if since else word) + ", not made by orch"}]
    if isinstance(f.get("what"), str) and f["what"].strip():
        facts.append({"label": "What it is", "value": _plain(f["what"])})
    # A plain program (no launchd/systemd entry) cannot be taken over: adopt refuses it, so the page draws no
    # button for it, only what was found (ORCH-934).
    panel: dict = {"facts": facts, "note": "orch leaves it alone until you say so."}
    if sid.startswith("process:"):  # no button, so the note must not promise one (no dead end)
        panel["note"] = "It was started by hand, so orch cannot manage it. orch leaves it alone."
    else:
        panel["buttons"] = [_btn("Manage with orch", "adopt", vid)]
    return {
        "id": vid,
        "title": _plain(name, 80),
        "state": {"label": f"{word}, not managed", "tone": "neutral"},
        "panel": panel,
    }


def _summary(rows: list[dict]) -> str:
    n = {s: sum(1 for r in rows if r["state"] == s) for s in WORD}
    return " · ".join(
        [f"{n['running']} running"] + [f"{n[s]} {s}" for s in ("stopped", "failing", "unknown") if n[s]]
    )


def _recovered_notice(rows: list[dict]) -> str | None:
    """'Runs fine again. Budget guard kept stopping; it has run fine since today 16:52.' (the first part is the badge)."""
    back = [r for r in rows if isinstance(r.get("recovered"), dict) and _when(r["recovered"].get("since"))]
    if not back:
        return None
    first, when = back[0], _when(back[0]["recovered"]["since"])
    if len(back) == 1:
        return _plain(f"Runs fine again. {first['name']} kept stopping; it has run fine since {when}.")
    return _plain(
        f"Runs fine again. {first['name']} and {len(back) - 1} more kept stopping; they run fine again."
    )


def build(root, listing: tuple[list[dict], int, str | None], found: list[dict] | None = None) -> dict:
    rows, bad, note = listing
    order = [r for r in rows if r["state"] == "failing"] + [r for r in rows if r["state"] != "failing"]
    groups: list[dict] = []
    if order:
        items = [_service_item(Path(root), r) for r in order[:50]]
        groups.append({"title": "Managed with orch", "meta": _summary(rows), "items": items})
    found_items = [i for i in (_found_item(f) for f in found or [] if isinstance(f, dict)) if i][:50]
    if found_items:
        found_group: dict = {"title": "Found on this computer", "items": found_items}
        if not order:  # the Managed group is left out when it is empty: say so in one line
            found_group["meta"] = "orch manages none of these yet"
        groups.append(found_group)
    view: dict = {
        "schema": "orch.addon-view/1",
        "generated_at": store.now(),
        "blocks": [
            {
                "type": "split",
                "title": "Services",
                "param": "svc",
                "groups": groups,
                "empty": {
                    "title": "No services yet",
                    "text": "When a ticket needs something to keep running on this computer, it shows up here.",
                    # ORCH-1697: a quiet link, not the page's filled button: chatting starts a paid helper
                    "link": {"label": "Ask the helper", "to": "app:chat"},
                },
            },
            {
                "type": "footnote",
                "text": "Timed jobs that run and end are in Automation.",
                "link": {"label": "Open Automation", "to": "app:addon/automation"},
            },
        ],
    }
    if note:
        view["notice"] = _plain(note)
        view["notice_tone"] = "warn"
    elif bad:
        view["notice"] = f"{bad} service file(s) could not be read and are left out."
        view["notice_tone"] = "warn"
    elif _recovered_notice(rows):
        view["notice"] = _recovered_notice(rows)
        view["notice_tone"] = "good"
    return view
