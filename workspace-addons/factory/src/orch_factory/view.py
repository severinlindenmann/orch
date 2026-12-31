"""Read-only dashboard blocks."""

from datetime import datetime, timedelta

from . import authority, autopilot, flow, orchcli, service
from .commands import listing
from .store import Refused, Store, clock, now


def plain(text):
    return " ".join(str(text).replace("<", "").replace(">", "").split())[:200] or "Untitled"


def view(root):
    orders = listing(root)
    store = Store(root)
    tickets = orchcli.own_tickets(root)
    by_id = {x["id"]: x for x in tickets}
    stops = []
    for t in orders:
        # A stop the agent decided under a valid autopilot grant no longer needs you.
        ticket = by_id.get(t["order"])
        if ticket is None:
            continue
        try:
            d = flow.derive(root, store, ticket, tickets)
        except Refused:
            continue
        t["questions"] = [q for q in t["questions"] if q["id"] not in d["decided_ok"]]
        if d["open"] and d["open"]["row"]["kind"] == "factory:stop":
            stops.append((t, d["open"]["data"]["stage"]))
    local = clock().astimezone()  # the same clock as the journal stamps, so "today" counts what it shows
    monday = (local - timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    journal = store.journal_read()
    shipped = {
        r["order"]
        for r in journal
        if r["type"] == "shipped" and monday <= datetime.fromisoformat(r["at"]) <= local
    }
    # an order a person closed (done or dropped) neither runs nor waits for anyone (#2739: the list says so too)
    live = [t for t in orders if not authority.closed(by_id.get(t["order"]))]
    waiting = [
        t for t in live if not t["started"] and any(q["kind"] == "factory:start" for q in t["questions"])
    ]
    running = [t for t in live if t["started"] and t["stage"] not in ("shipped", "cancelled")]
    finished = [t for t in orders if t["order"] in shipped]
    needs = [t for t in live if any(q["kind"] != "factory:start" for q in t["questions"])]
    blocks = [
        {"type": "stat", "label": label, "value": len(items)}
        for label, items in (
            ("Waiting for your Start", waiting),
            ("Needs you", needs),
            ("Running", running),
            ("Shipped this week", finished),
        )
    ]
    for title, items in (
        ("Proposals waiting for Start", waiting),
        ("Running", running),
        ("Shipped this week", finished),
    ):
        blocks.append(
            {
                "type": "list",
                "title": title,
                "items": [
                    {
                        "title": plain(t["title"]),
                        "link": t["order"],
                        "subtitle": "running"
                        if t["started"] and t["stage"] == "proposed"
                        else plain(t["stage"]),
                    }
                    for t in items[:50]
                ],
                "more": max(0, len(items) - 50),
            }
        )
    blocks.append(
        {
            "type": "list",
            "title": "Pauses waiting for you",
            "items": [
                {"title": plain(t["title"]), "link": t["order"], "subtitle": "pause at " + plain(stage)}
                for t, stage in stops[:50]
            ],
            "more": max(0, len(stops) - 50),
        }
    )
    if service.page_url(root, clean=False):  # the link resolves against the checked [page] url
        blocks.append(
            {
                "type": "list",
                "title": "Factory page",
                "items": [
                    {"title": "Open Factory", "subtitle": "Orders, pauses and autopilot", "link": "addon:"}
                ],
            }
        )
    out = {"schema": "orch.addon-view/1", "generated_at": now(), "blocks": blocks}
    granted = [g for g in autopilot.grants(store, tickets) if clock() < g["until"]]
    if granted:
        today = sum(
            1
            for r in journal
            if r["type"] == "decided" and datetime.fromisoformat(r["at"]).astimezone().date() == local.date()
        )
        until = max(g["until"] for g in granted).astimezone().strftime("%d %b %H:%M")
        out["notice"] = f"Autopilot is on until {until} · decided today: {today}"
        out["notice_tone"] = "good"
    warning = autopilot.day_warning(autopilot.day_status(root, store, tickets, journal))
    if warning:  # a heads-up only: nothing is stopped
        out["notice"] = f"{warning} · {out['notice']}" if "notice" in out else warning
        out["notice_tone"] = "warn"
        blocks.append(
            {
                "type": "list",
                "title": "Heads-up",
                "items": [{"title": warning, "subtitle": "no action needed"}],
            }
        )
    if not service.running_pid(root, clean=False):
        off = "Factory watcher off — answers wait until it runs"
        out["notice"] = f"{off} · {out['notice']}" if "notice" in out else off
        out["notice_tone"] = "warn"
    return out
