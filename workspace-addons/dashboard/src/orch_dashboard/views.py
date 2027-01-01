"""Pull an add-on view: `orch <name> view --json` (2 s, 256 KB), check it, keep the last good one in memory.
The dashboard never imports add-on code and never shows anything that failed the check."""

from __future__ import annotations

import copy
import json
import math
import os
import re
import signal
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from .data import _argv0, _child_env

TIMEOUT = 10.0  # a view that starts other orch commands (Focus with live sessions) needs more than 2 s on a busy machine
VIEW_FRESH = 5.0  # seconds a good view is served without pulling again
# seconds a good view is served at once while one pull renews it. The open tab asks again every 15 s, so an older
# view stands for one poll at most; a pull on every first open after two quiet minutes took 3 s for Services on a
# big workspace (ORCH-3584). An action still forgets every view (pulled again before answering).
VIEW_KEEP = 15 * 60.0
MAX_BYTES = 256 * 1024
REFUSAL_MAX = 200  # characters of an add-on's own sentence on its card or panel
MAX_PAGED_KEPT = 40  # pages above 1 held at once (ORCH-3614)
MAX_PAGE = 10_000  # the highest list page a view may name or the page may ask for (ORCH-3614)
# ORCH-4320: a Home card or a ticket panel of an add-on is a view too (`orch <name> <args>`), held under its own key
# (`<name>#home<i>`, `<name>#ticket<i>@<ticket id>`); only these blocks are drawn there.
PLACE_BLOCKS = ("stat", "list", "chart", "chips", "table", "headline", "meter", "board")
PLACE_ROWS = 5  # rows of a board, table or meter there; the rest is counted ("and 3 more")
MAX_PLACES_KEPT = 60
TONES = ("neutral", "good", "warn", "needs-you", "bad")
BLOCKS = (
    "stat",
    "list",
    "calendar",
    "timeline",
    "chips",
    "table",
    "footnote",
    "settings",
    "radio",
    "split",
    "chart",
    "flow",
    "contacts",
    "conversations",
    "workspaces",
    "headline",
    "meter",
    "board",
    "own",
)
# Same pattern as `link` in contracts/addon-view.schema.json (tests/test_views.py compares them).
_LINK = re.compile(
    r"""^(t_[a-z0-9]{6,16}|https://[^\s<>"'`]+|http://(127\.0\.0\.1|localhost):[0-9]{1,5}/?|addon:(?![/\\])(?!.*\.\.)[A-Za-z0-9_./?=&%-]{0,300}|app:(home|tickets|notes|chat|settings|addon)(/[a-z][a-z0-9-]{0,31}){0,2}|app:chat/ws_[a-z0-9]{10}(/m_[a-z0-9]{16})?)$"""
)
OWN_FILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,40}\.html")  # same as `ownFile` in the schema
LAYOUTS = ("one", "two", "side")
ACCENTS = ("mint", "blue", "violet")
MAX_OWN = 4  # own pieces in one view
MAX_DATA = 64 * 1024  # bytes of `data` as JSON
_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HM = re.compile(r"^[0-2][0-9]:[0-5][0-9]$")
_KEY = re.compile(r"^[a-z_][a-z0-9_]{0,31}$")
COL_TYPES = ("text", "number", "duration", "date", "tone")


def _display(container, key, n=200):
    """Bound display text without letting one long field hide an otherwise useful page.

    Check the entire string before clipping; markup beyond the limit is still refused.
    Links, identifiers and action arguments use their own strict validators.
    Only check_view's private copy is changed.
    """
    value = container.get(key) if isinstance(container, dict) else container[key]
    if not isinstance(value, str) or not value or "<" in value or ">" in value:
        return False
    if len(value) > n:
        container[key] = value[: n - 1] + "…"
    return True


def _opt_text(d, key, n=200):
    return key not in d or _display(d, key, n)


def _opt(d, k, ok):
    return k not in d or ok(d[k])


def _tone(v):
    return v in TONES


def _link(v):
    return isinstance(v, str) and len(v) <= 500 and bool(_LINK.fullmatch(v))


def _chip(c):
    return isinstance(c, dict) and _display(c, "label", 60) and _opt(c, "tone", _tone)


_OP = re.compile(r"^[a-z][a-z.]{0,31}$")


def _keys_only(d, allowed):
    return isinstance(d, dict) and set(d) <= set(allowed)


def _action(a):
    """{op, args}: flat scalars only; never a command line (extra keys such as `command` break the view)."""
    if not (_keys_only(a, ("op", "args")) and isinstance(a.get("op"), str) and _OP.fullmatch(a["op"])):
        return False
    args = a.get("args", {})
    return (
        isinstance(args, dict)
        and len(args) <= 6
        and all(
            _KEY.fullmatch(str(k))
            and (
                isinstance(v, bool)
                or _finite(v)
                or (isinstance(v, str) and len(v) <= 200 and "<" not in v and ">" not in v)
            )
            for k, v in args.items()
        )
    )


def _pagelink(v, n=40):
    return _keys_only(v, ("label", "to")) and _display(v, "label", n) and _link(v.get("to"))


def _meta(b):
    return _opt_text(b, "meta", 60)


def _empty(e):
    return (
        _keys_only(e, ("title", "text", "mark", "button", "link"))
        and _display(e, "title", 60)
        and _opt_text(e, "text")
        and e.get("mark", "arrow") in ("arrow", "repeat", "dash")
        and _opt(e, "button", _pagelink)
        and _opt(e, "link", _pagelink)
    )


def _header(h):
    return (
        _keys_only(h, ("status", "link", "button"))
        and _opt(h, "status", _chip)
        and _opt(h, "link", _pagelink)
        and _opt(h, "button", _button)
    )


def _button(b):
    return (
        _keys_only(b, ("label", "action"))
        and _display(b, "label", 30)
        and _action(b.get("action"))
        and not b["action"].get("args")
    )


def _detail_ok(d):
    # Copy copies `value`: a row that shows `lines` instead must not carry a hidden value to copy.
    if isinstance(d, dict) and d.get("copy") and ("lines" in d or "value" not in d):
        return False
    # ORCH-5665: a value too long to show is cut below; Copy would then copy the cut text, so it is not offered
    if isinstance(d, dict) and d.get("copy") and isinstance(d.get("value"), str) and len(d["value"]) > 200:
        d.pop("copy")
    return (
        _keys_only(d, ("label", "value", "lines", "tone", "copy"))
        and _display(d, "label", 30)
        and _opt_text(d, "value")
        and _opt(d, "tone", _tone)
        and _opt(d, "copy", lambda v: isinstance(v, bool))
        and _opt(
            d,
            "lines",
            lambda v: isinstance(v, list) and len(v) <= 5 and all(_display(v, i) for i in range(len(v))),
        )
    )


def _ticket_ref_ok(t):
    return (
        _keys_only(t, ("id", "key", "title", "status"))
        and isinstance(t.get("id"), str)
        and bool(re.fullmatch(r"^t_[a-z0-9]{6,16}$", t["id"]))
        and _display(t, "title")
        and _opt_text(t, "key", 24)
        and _opt(t, "status", _chip)
    )


def _toggle_ok(t):
    return (
        _keys_only(t, ("on", "label", "text", "action"))
        and isinstance(t.get("on"), bool)
        and _display(t, "label", 60)
        and ("text" not in t or _display(t, "text", 24))
        and _action(t.get("action"))
    )


def _row_action_ok(a):
    return (
        _keys_only(a, ("label", "action", "confirm", "tone"))
        and _display(a, "label", 30)
        and _action(a.get("action"))
        and _opt_text(a, "confirm", 80)
        and a.get("tone", "neutral") in ("neutral", "bad")
    )


def _accordion_ok(i):
    return (
        _opt(i, "detail", lambda v: isinstance(v, list) and len(v) <= 12 and all(map(_detail_ok, v)))
        and _opt(i, "tickets", lambda v: isinstance(v, list) and len(v) <= 10 and all(map(_ticket_ref_ok, v)))
        and _opt(i, "toggle", _toggle_ok)
        and _opt(i, "actions", lambda v: isinstance(v, list) and len(v) <= 5 and all(map(_row_action_ok, v)))
    )


def _item_ok(it, required, extra):
    return (
        isinstance(it, dict)
        and all(k in it for k in required)
        and _opt(it, "tone", _tone)
        and _opt(it, "link", _link)
        and extra(it)
    )


_SPLIT_ID = re.compile(r"^[a-z0-9][a-z0-9_.:-]{0,63}$")


def _lines_ok(v, lo, hi):
    return isinstance(v, list) and lo <= len(v) <= hi and all(_display(v, i) for i in range(len(v)))


def _confirm_ok(c):
    """Ask once before a split button is sent (a job marked important, ORCH-641): title, lines, Keep label."""
    return (
        _keys_only(c, ("title", "lines", "keep"))
        and _display(c, "title", 80)
        and _lines_ok(c.get("lines"), 1, 5)
        and _opt_text(c, "keep", 30)
    )


def _split_button_ok(b):
    return (
        _keys_only(b, ("label", "action", "link", "primary", "confirm", "safe"))
        and _display(b, "label", 30)
        and _opt(b, "action", _action)
        and _opt(b, "link", _link)
        and _opt(b, "primary", lambda v: isinstance(v, bool))
        and _opt(b, "safe", lambda v: isinstance(v, bool))
        and _opt(b, "confirm", _confirm_ok)
    )


def _buttons_ok(v, lo, hi):
    return isinstance(v, list) and lo <= len(v) <= hi and all(map(_split_button_ok, v))


def _fact_ok(f):
    return (
        _keys_only(f, ("label", "value", "tone", "link", "switch"))
        and _display(f, "label", 30)
        and _opt_text(f, "value")
        and _opt(f, "tone", _tone)
        and _opt(f, "link", _link)
        and _opt(f, "switch", _toggle_ok)
    )


def _meter_item_ok(m):
    return (
        _keys_only(m, ("label", "value", "max", "text", "tone"))
        and _display(m, "label", 40)
        and _finite(m.get("value"))
        and _opt(m, "max", lambda v: _finite(v) and v > 0)
        and _opt_text(m, "text", 60)
        and _opt(m, "tone", _tone)
    )


def _meters_ok(v, most=6):
    return isinstance(v, list) and len(v) <= most and all(map(_meter_item_ok, v))


def _board_item_ok(i):
    return (
        _keys_only(
            i, ("id", "title", "subtitle", "state", "icon", "text", "note", "old", "meters", "actions")
        )
        and _opt(i, "id", lambda v: isinstance(v, str) and bool(_SPLIT_ID.fullmatch(v)))
        and ("actions" not in i or "id" in i)
        and _display(i, "title", 80)
        and _opt_text(i, "subtitle", 80)
        and _chip(i.get("state"))
        and _opt(i, "icon", lambda v: isinstance(v, str) and bool(_ICON.fullmatch(v)))
        and _opt_text(i, "text")
        and _opt_text(i, "note", 60)
        and _opt(i, "old", lambda v: isinstance(v, bool))
        and _opt(i, "meters", _meters_ok)
        and _opt(i, "actions", lambda v: _buttons_ok(v, 0, 4))
    )


def _kit_ok(b):
    """The blocks of the building kit (ORCH-4744): headline, meter, board and the add-on's own piece."""
    t = b["type"]
    if t == "headline":
        return (
            _keys_only(b, ("type", "title", "text", "tone"))
            and _display(b, "title", 80)
            and _opt_text(b, "text")
            and _opt(b, "tone", _tone)
        )
    if t == "own":
        return (
            _keys_only(b, ("type", "title", "file"))
            and _opt_text(b, "title", 60)
            and isinstance(b.get("file"), str)
            and bool(OWN_FILE.fullmatch(b["file"]))
        )
    looks = ("bars", "dials") if t == "meter" else ("rows", "tiles", "bars", "dials")
    items = b.get("items")
    return (
        _keys_only(b, ("type", "title", "meta", "look", "items", "empty"))
        and _opt_text(b, "title", 60)
        and _meta(b)
        and b.get("look", looks[0]) in looks
        and _opt(b, "empty", _empty)
        and (
            _meters_ok(items, 12)
            if t == "meter"
            else isinstance(items, list) and len(items) <= 30 and all(map(_board_item_ok, items))
        )
    )


def _panel_ok(p):
    log, danger = p.get("log"), p.get("danger")
    conf = danger.get("confirm") if isinstance(danger, dict) else None
    return (
        _keys_only(p, ("text", "buttons", "facts", "note", "log", "danger", "meters", "look"))
        and _opt(p, "meters", _meters_ok)
        and p.get("look", "bars") in ("bars", "dials")
        and _opt_text(p, "text")
        and _opt(p, "buttons", lambda v: _buttons_ok(v, 0, 4))
        and _opt(p, "facts", lambda v: isinstance(v, list) and len(v) <= 12 and all(map(_fact_ok, v)))
        and _opt_text(p, "note")
        and (
            log is None
            or (
                _keys_only(log, ("title", "lines", "empty"))
                and _lines_ok(log.get("lines"), 0, 100)
                and _opt_text(log, "title", 40)
                and _opt_text(log, "empty")
            )
        )
        and (
            danger is None
            or (
                _keys_only(danger, ("label", "note", "action", "confirm"))
                and _display(danger, "label", 30)
                and _opt_text(danger, "note")
                and _action(danger.get("action"))
                and _keys_only(conf, ("title", "lines", "keep"))
                and _display(conf, "title", 80)
                and _lines_ok(conf.get("lines"), 1, 5)
                and _opt_text(conf, "keep", 30)
            )
        )
    )


def _split_item_ok(it):
    q = it.get("question") if isinstance(it, dict) else None
    return (
        _keys_only(it, ("id", "title", "state", "action", "question", "panel"))
        and isinstance(it.get("id"), str)
        and bool(_SPLIT_ID.fullmatch(it["id"]))
        and _display(it, "title", 80)
        and _chip(it.get("state"))
        and _opt(it, "action", _split_button_ok)
        and (
            q is None
            or (
                _keys_only(q, ("title", "text", "buttons"))
                and _display(q, "title", 80)
                and _opt_text(q, "text")
                and _buttons_ok(q.get("buttons"), 1, 3)
            )
        )
        and isinstance(it.get("panel"), dict)
        and _panel_ok(it["panel"])
    )


def _split_ok(b):
    groups = b.get("groups")
    return (
        _keys_only(b, ("type", "title", "param", "empty", "groups"))
        and _opt_text(b, "title", 60)
        and _opt(b, "param", lambda v: isinstance(v, str) and bool(re.fullmatch(r"^[a-z]{1,12}$", v)))
        and _opt(b, "empty", _empty)
        and isinstance(groups, list)
        and len(groups) <= 4
        and all(
            _keys_only(g, ("title", "meta", "items"))
            and _display(g, "title", 60)
            and _meta(g)
            and isinstance(g.get("items"), list)
            and len(g["items"]) <= 50
            and all(map(_split_item_ok, g["items"]))
            for g in groups
        )
    )


def _by_key(v, ok):
    return isinstance(v, dict) and len(v) <= 6 and all(_KEY.fullmatch(str(k)) and ok(x) for k, x in v.items())


def _finite(v) -> bool:
    """A JSON number: never NaN or Infinity (json.dumps sends them as words no browser parses, ORCH-3709)."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _num(v):
    return _finite(v) and v >= 0


def _chart_ok(b):
    labels, series = b.get("labels"), b.get("series")
    return (
        _keys_only(b, ("type", "title", "meta", "span", "labels", "series", "stacked", "empty"))
        and _opt_text(b, "title", 60)
        and _meta(b)
        and b.get("span", "half") == "half"
        and _opt(b, "stacked", lambda v: isinstance(v, bool))
        and _opt(b, "empty", _empty)
        and isinstance(labels, list)
        and 1 <= len(labels) <= 31
        and all(_display(labels, i, 16) for i in range(len(labels)))
        and isinstance(series, list)
        and 1 <= len(series) <= 3
        and all(
            _keys_only(x, ("name", "tone", "values"))
            and _display(x, "name", 24)
            and _opt(x, "tone", _tone)
            and isinstance(x.get("values"), list)
            and len(x["values"]) == len(labels)  # one number per label: a short series is not drawn as zeros
            and all(map(_num, x["values"]))
            for x in series
        )
    )


def _flow_item_ok(it):
    return (
        _keys_only(it, ("label", "place", "hint", "tone", "link"))
        and _display(it, "label", 24)
        and _opt(it, "place", lambda v: _int(v) and 1 <= v <= 999)
        and _opt_text(it, "hint")
        and _opt(it, "tone", _tone)
        and _opt(it, "link", _link)
    )


def _flow_stage_ok(s):
    keys = (
        "label",
        "value",
        "text",
        "tone",
        "active",
        "button",
        "items",
        "more",
        "progress",
        "bars",
        "bars_label",
    )
    return (
        _keys_only(s, keys)
        and _display(s, "label", 30)
        and _display(s, "value", 40)
        and _opt_text(s, "text")
        and _opt(s, "tone", _tone)
        and _opt(s, "active", lambda v: isinstance(v, bool))
        and _opt(s, "button", _row_button)
        and _opt(s, "items", lambda v: isinstance(v, list) and len(v) <= 30 and all(map(_flow_item_ok, v)))
        and _opt(s, "more", _int)
        and _opt(
            s,
            "progress",
            lambda p: (
                _keys_only(p, ("value", "max", "label"))
                and _num(p.get("value"))
                and _num(p.get("max"))
                and p["max"] > 0
                and _display(p, "label")
            ),
        )
        and _opt(
            s,
            "bars",
            lambda v: (
                isinstance(v, list)
                and len(v) <= 24
                and all(
                    _keys_only(x, ("value", "tone", "hint"))
                    and _num(x.get("value"))
                    and _opt(x, "tone", _tone)
                    and _opt_text(x, "hint")
                    for x in v
                )
            ),
        )
        and _opt_text(s, "bars_label")
    )


def _flow_ok(b):
    stages = b.get("stages")
    return (
        _keys_only(b, ("type", "title", "link", "meta", "stages"))
        and _display(b, "title", 60)
        and _opt(b, "link", _link)
        and _meta(b)
        and isinstance(stages, list)
        and 1 <= len(stages) <= 4
        and all(map(_flow_stage_ok, stages))
    )


def _block_ok(b) -> bool:
    t = b.get("type") if isinstance(b, dict) else None
    if t == "stat":
        v = b.get("value")
        return (
            _display(b, "label", 40)
            and (_display(b, "value", 60) or _finite(v))
            and _opt_text(b, "text")
            and _opt(b, "tone", _tone)
        )
    if t in ("headline", "meter", "board", "own"):
        return _kit_ok(b)
    if t == "list":
        items = b.get("items")
        return (
            _display(b, "title", 60)
            and isinstance(items, list)
            and len(items) <= 50
            and _opt(b, "more", _int)
            and _meta(b)
            and _opt(b, "count", _int)
            and b.get("span", "half") == "half"
            and _opt(b, "compact", lambda v: isinstance(v, bool))
            and _opt(b, "above", lambda v: isinstance(v, bool))
            and _opt(b, "fold", lambda v: _int(v) and v <= 50)
            and _opt(b, "page", _list_page)
            and _opt(b, "menu", lambda v: isinstance(v, bool))
            and _opt(b, "sort", lambda v: isinstance(v, bool))
            and _opt(b, "empty", _empty)
            and all(
                _item_ok(
                    i,
                    ("title",),
                    lambda i: (
                        _display(i, "title")
                        and _opt_text(i, "subtitle")
                        and _opt(i, "tag", lambda v: isinstance(v, str) and bool(_FIND_TAG.fullmatch(v)))
                        and _opt(i, "icon", lambda v: isinstance(v, str) and bool(_ICON.fullmatch(v)))
                        and _opt(i, "when", _when)
                        and _opt(
                            i,
                            "meta",
                            lambda m: (
                                isinstance(m, list)
                                and len(m) <= 3
                                and all(_display(m, i) for i in range(len(m)))
                            ),
                        )
                        and _opt(
                            i, "chips", lambda c: isinstance(c, list) and len(c) <= 6 and all(map(_chip, c))
                        )
                        and _accordion_ok(i)
                    ),
                )
                for i in items
            )
        )
    if t == "calendar":
        days = b.get("days")
        return (
            _opt_text(b, "title", 60)
            and _meta(b)
            and isinstance(days, list)
            and len(days) <= 14
            and all(
                isinstance(d, dict)
                and isinstance(d.get("date"), str)
                and _DATE.fullmatch(d["date"])
                and isinstance(d.get("items"), list)
                and len(d["items"]) <= 20
                and all(
                    _item_ok(
                        i,
                        ("title",),
                        lambda i: (
                            _display(i, "title", 80)
                            and _opt(i, "time", lambda v: isinstance(v, str) and bool(_HM.fullmatch(v)))
                            and _opt_text(i, "every", 24)
                            and _opt_text(i, "note", 60)
                        ),
                    )
                    for i in d["items"]
                )
                for d in days
            )
        )
    if t == "timeline":
        items = b.get("items")
        return (
            _opt_text(b, "title", 60)
            and _meta(b)
            and isinstance(items, list)
            and len(items) <= 50
            and all(
                _item_ok(
                    i,
                    ("at", "text"),
                    lambda i: (
                        isinstance(i["at"], str) and bool(_TIME.fullmatch(i["at"])) and _display(i, "text")
                    ),
                )
                for i in items
            )
        )
    if t == "chips":
        items = b.get("items")
        return (
            _opt_text(b, "title", 60)
            and _meta(b)
            and isinstance(items, list)
            and len(items) <= 30
            and all(map(_chip, items))
        )
    if t == "table":
        cols, rows = b.get("columns"), b.get("rows")
        if not (
            isinstance(cols, list) and 1 <= len(cols) <= 6 and isinstance(rows, list) and len(rows) <= 100
        ):
            return False
        if not (
            _opt_text(b, "title", 60)
            and _opt(b, "more", _int)
            and _meta(b)
            and _opt(b, "compact", lambda v: isinstance(v, bool))
            and _opt(b, "filter", lambda v: isinstance(v, str) and bool(_KEY.fullmatch(v)))
            and _opt(b, "fold", lambda v: _int(v) and 1 <= v <= 100)
        ):
            return False
        if not all(
            isinstance(c, dict)
            and isinstance(c.get("key"), str)
            and _KEY.fullmatch(c["key"])
            and _display(c, "label", 24)
            and c.get("type") in COL_TYPES
            for c in cols
        ):
            return False
        return all(
            isinstance(r, dict)
            and isinstance(r.get("cells"), dict)
            and _opt(r, "link", _link)
            and _opt_text(r, "subtitle")
            and _opt(r, "links", lambda v: _by_key(v, _link))
            and _opt(r, "tones", lambda v: _by_key(v, _tone))
            and _opt(r, "toggle", _toggle_ok)
            and _opt(
                r, "actions", lambda v: isinstance(v, list) and len(v) <= 4 and all(map(_row_action_ok, v))
            )
            and all(
                _KEY.fullmatch(str(k)) and (v is None or _finite(v) or _display(r["cells"], k))
                for k, v in r["cells"].items()
            )
            for r in rows
        )
    if t == "chart":
        return _chart_ok(b)
    if t == "flow":
        return _flow_ok(b)
    if t == "footnote":
        return _keys_only(b, ("type", "text", "link")) and _display(b, "text") and _opt(b, "link", _pagelink)
    if t == "settings":
        rows = b.get("rows")
        return (
            _keys_only(b, ("type", "title", "rows"))
            and _display(b, "title", 60)
            and isinstance(rows, list)
            and 1 <= len(rows) <= 12
            and all(
                _keys_only(r, ("label", "value", "note", "tone", "button"))
                and _display(r, "label", 30)
                and _display(r, "value", 120)
                and _opt_text(r, "note")
                and _opt(r, "tone", _tone)
                and _opt(r, "button", _row_button)
                for r in rows
            )
        )
    if t == "split":
        return _split_ok(b)
    if t == "contacts":
        return _contacts_ok(b)
    if t == "conversations":
        return _conversations_ok(b)
    if t == "workspaces":
        return _workspaces_ok(b)
    if t == "radio":
        opts = b.get("options")
        return (
            _keys_only(b, ("type", "title", "options"))
            and _display(b, "title", 60)
            and isinstance(opts, list)
            and 2 <= len(opts) <= 5
            and all(
                _keys_only(o, ("label", "selected", "action", "link"))
                and _display(o, "label", 60)
                and isinstance(o.get("selected"), bool)
                and _opt(o, "action", _action)
                and _opt(o, "link", _link)
                for o in opts
            )
        )
    return False


# Contacts with fingerprint and state (ORCH-1203; contracts/addon-view.schema.json $defs/contacts)
_PEER = re.compile(r"^(ws|ph)_[a-z0-9]{10}$")
_FP = re.compile(r"^[0-9A-Z]{4}( [0-9A-Z]{4}){7}$")
TRUST_STATES = ("new_key", "changed", "not_accepted", "not_valid", "withdrawn", "accepted")


def _fp(v):
    return isinstance(v, str) and bool(_FP.fullmatch(v))


def _contact_ok(c):
    return (
        _keys_only(
            c,
            (
                "id",
                "name",
                "relay_name",
                "kind",
                "state",
                "fingerprint",
                "old_fingerprint",
                "held",
                "refused",
                "accepted_at",
                "withdrawn_at",
            ),
        )
        and isinstance(c.get("id"), str)
        and bool(_PEER.fullmatch(c["id"]))
        and _display(c, "name", 60)
        and _opt_text(c, "relay_name", 60)
        and c.get("kind") in ("workspace", "phone")
        and c.get("state") in TRUST_STATES
        and _fp(c.get("fingerprint"))
        and _opt(c, "old_fingerprint", _fp)
        and _int(c.get("held"))
        and _opt(c, "refused", _int)
        and all(
            _opt(c, k, lambda v: isinstance(v, str) and bool(_TIME.fullmatch(v)))
            for k in ("accepted_at", "withdrawn_at")
        )
    )


def _contacts_ok(b):
    items, own = b.get("items"), b.get("own")
    return (
        _keys_only(b, ("type", "title", "own", "items"))
        and _opt_text(b, "title", 60)
        and (
            own is None
            or (
                _keys_only(own, ("name", "fingerprint"))
                and _fp(own.get("fingerprint"))
                and _opt_text(own, "name", 60)
            )
        )
        and isinstance(items, list)
        and len(items) <= 200
        and all(map(_contact_ok, items))
    )


# One conversation per workspace (RP5; contracts/addon-view.schema.json $defs/conversations)
_WS = re.compile(r"^ws_[a-z0-9]{10}$")
_MID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


def _message_ok(m):
    return (
        _keys_only(m, ("id", "who", "at", "text", "file", "task", "state", "note"))
        and isinstance(m.get("id"), str)
        and bool(_MID.fullmatch(m["id"]))
        and m.get("who") in ("you", "them")
        and _display(m, "at", 40)
        and _opt_text(m, "text")
        and _opt(
            m,
            "file",
            lambda f: (
                _keys_only(f, ("name", "size")) and _display(f, "name", 120) and _opt_text(f, "size", 20)
            ),
        )
        and _opt(
            m,
            "task",
            lambda t: (
                _keys_only(t, ("title", "from", "note"))
                and _display(t, "title")
                and _opt_text(t, "from", 24)
                and _opt_text(t, "note")
            ),
        )
        and _opt(m, "state", _chip)
        and _opt_text(m, "note", 60)
    )


def _conversation_ok(c):
    msgs = c.get("messages") if isinstance(c, dict) else None
    return (
        _keys_only(c, ("id", "name", "about", "last", "badge", "offline", "messages"))
        and isinstance(c.get("id"), str)
        and bool(_WS.fullmatch(c["id"]))
        and _display(c, "name", 60)
        and _opt_text(c, "about", 80)
        and _opt_text(c, "last", 60)
        and _opt(c, "badge", _chip)
        and _opt_text(c, "offline")
        and isinstance(msgs, list)
        and len(msgs) <= 30
        and all(map(_message_ok, msgs))
    )


def _conversations_ok(b):
    items = b.get("items")
    return (
        _keys_only(b, ("type", "title", "items"))
        and _opt_text(b, "title", 60)
        and isinstance(items, list)
        and len(items) <= 12
        and all(map(_conversation_ok, items))
    )


# Workspace contact cards (ORCH-4229; contracts/addon-view.schema.json $defs/workspaces)
# a workspace tag (relay-api.md); `_FIND_TAG` further down is a list item tag: two rules, two names
_WS_TAG = re.compile(r"^[a-z0-9-]{1,24}$")
_LOOK_ICON = re.compile(r"^[a-z0-9-]{1,40}$")
_LOOK_COLOR = re.compile(r"^[a-z]{1,20}$")
_RIGHT = ("yes", "always", "ask", "no")


def _tags_ok(v):
    return isinstance(v, list) and len(v) <= 8 and all(isinstance(t, str) and _WS_TAG.fullmatch(t) for t in v)


def _look_ok(d):
    i, c = d.get("icon"), d.get("color")
    return (i is None or (isinstance(i, str) and bool(_LOOK_ICON.fullmatch(i)))) and (
        c is None or (isinstance(c, str) and bool(_LOOK_COLOR.fullmatch(c)))
    )


def _rights_ok(r):
    return _keys_only(r, ("tasks", "work")) and r.get("tasks") in _RIGHT and r.get("work") in _RIGHT


_GRANT = re.compile(r"g_[a-z0-9]{16}")


def _always_ok(a):
    """The card's live Always by right (ORCH-4462): grant ids only, what Take back sends."""
    return _keys_only(a, ("tasks", "work")) and all(
        isinstance(ids, list)
        and len(ids) <= 8
        and all(isinstance(i, str) and _GRANT.fullmatch(i) for i in ids)
        for ids in a.values()
    )


def _ws_card_ok(w):
    return (
        _keys_only(
            w,
            (
                "id",
                "name",
                "icon",
                "color",
                "online",
                "seen",
                "description",
                "tags",
                "messages",
                "files",
                "you",
                "they",
                "link",
                "last",
                "always",
            ),
        )
        and isinstance(w.get("id"), str)
        and bool(_WS.fullmatch(w["id"]))
        and _display(w, "name", 60)
        and _look_ok(w)
        and isinstance(w.get("online"), bool)
        and _opt_text(w, "seen", 40)
        and _opt_text(w, "description")
        and _tags_ok(w.get("tags"))
        and w.get("messages") in ("both", "out", "in", "none")
        and ("files" not in w or w["files"] in ("both", "out", "in", "none"))
        and _rights_ok(w.get("you"))
        and _rights_ok(w.get("they"))
        and _opt(w, "link", _link)
        and _opt_text(w, "last", 40)
        and _opt(w, "always", _always_ok)
    )


def _ws_phone_ok(p):
    return (
        _keys_only(p, ("name", "kind", "online", "seen", "days_left"))
        and _display(p, "name", 60)
        and p.get("kind") in ("phone", "browser")
        and isinstance(p.get("online"), bool)
        and _opt_text(p, "seen", 40)
        and _opt(p, "days_left", _int)
    )


def _workspaces_ok(b):
    items, own, phones = b.get("items"), b.get("own"), b.get("phones", [])
    return (
        _keys_only(b, ("type", "title", "own", "items", "phones", "empty", "unreachable"))
        and _opt(b, "unreachable", lambda v: isinstance(v, bool))
        and _opt_text(b, "title", 60)
        and (
            own is None
            or (
                _keys_only(own, ("name", "icon", "color", "description", "tags"))
                and _display(own, "name", 60)
                and _look_ok(own)
                and _opt_text(own, "description")
                and (own.get("tags") is None or _tags_ok(own["tags"]))
            )
        )
        and isinstance(items, list)
        and len(items) <= 50
        and all(map(_ws_card_ok, items))
        and isinstance(phones, list)
        and len(phones) <= 20
        and all(map(_ws_phone_ok, phones))
        and _opt(b, "empty", _empty)
    )


def _row_button(b):
    return _keys_only(b, ("label", "action")) and _display(b, "label", 30) and _action(b.get("action"))


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _list_page(p):
    """ORCH-3614: a list that is page `at` of `of` pages the add-on keeps; `from` rows come before it."""
    return (
        _keys_only(p, ("at", "of", "from"))
        and all(_int(p.get(k)) for k in ("at", "of", "from"))
        and 1 <= p["at"] <= p["of"] <= MAX_PAGE
    )


_ZONE = re.compile(r"^[A-Za-z0-9_+/-]{1,64}$")
_ZONE_TID = re.compile(r"^t_[a-z0-9]{1,32}$")


def _zones(z):
    """The repeat window's time zones (ORCH-1861): `new` and `repeats` {ticket id: zone}, IANA names only."""
    reps = z.get("repeats", {}) if isinstance(z, dict) else None
    return (
        _keys_only(z, ("new", "repeats"))
        and _opt(z, "new", lambda v: isinstance(v, str) and bool(_ZONE.fullmatch(v)))
        and isinstance(reps, dict)
        and len(reps) <= 500
        and all(
            isinstance(k, str) and _ZONE_TID.fullmatch(k) and isinstance(x, str) and _ZONE.fullmatch(x)
            for k, x in reps.items()
        )
    )


_FIND_TAG = re.compile(r"^[a-z]{1,12}$")  # what a list row is found by; a workspace's own tags: _WS_TAG
_ICON = re.compile(r"^[a-z][a-z-]{0,23}$")


def _when(w):
    return _keys_only(w, ("at", "ends")) and all(
        w.get(k) is None or (isinstance(w[k], str) and bool(_TIME.fullmatch(w[k]))) for k in ("at", "ends")
    )


def _find(f):
    """The view's search box and its filters (ORCH-3484)."""
    filters = f.get("filters", []) if isinstance(f, dict) else None
    return (
        _keys_only(f, ("placeholder", "filters"))
        and _display(f, "placeholder", 60)
        and isinstance(filters, list)
        and len(filters) <= 4
        and all(
            _keys_only(x, ("label", "tag"))
            and _display(x, "label", 20)
            and isinstance(x.get("tag"), str)
            and bool(_FIND_TAG.fullmatch(x["tag"]))
            for x in filters
        )
    )


def _own_parts(v: dict) -> dict:
    """The own page and the data for it (ORCH-4744). Bad data drops both, never the view: its blocks are shown."""
    out = {}
    if "data" in v:
        try:
            size = len(json.dumps(v["data"], allow_nan=False).encode())
        except (ValueError, RecursionError):
            return {}
        if not isinstance(v["data"], dict) or size > MAX_DATA:
            return {}
        out["data"] = v["data"]
    if isinstance(v.get("own_page"), str) and OWN_FILE.fullmatch(v["own_page"]):
        out["own_page"] = v["own_page"]
    return out


def check_view(v) -> dict | None:
    """Clip display text, drop unknown blocks, or return None for other contract violations."""
    v = copy.deepcopy(v)
    if not (
        isinstance(v, dict)
        and v.get("schema") == "orch.addon-view/1"
        and isinstance(v.get("generated_at"), str)
        and _TIME.fullmatch(v["generated_at"])
        and isinstance(v.get("blocks"), list)
        and len(v["blocks"]) <= 40
        and _opt_text(v, "notice")
        and _opt(v, "notice_tone", _tone)
        and _opt(v, "button", _button)
        and _opt(v, "header", _header)
        and ("button" not in v or "notice" in v)
    ):
        return None
    blocks = []
    for b in v["blocks"]:
        if isinstance(b, dict) and b.get("type") in BLOCKS:
            column = b.pop("column", None)  # any block may stand in a column (view `layout`)
            if column not in (None, 1, 2) or isinstance(column, bool) or not _block_ok(b):
                return None
            blocks.append(b if column is None else {**b, "column": column})
        elif not isinstance(b, dict) or not isinstance(b.get("type"), str):
            return None
    if sum(b["type"] == "own" for b in blocks) > MAX_OWN:
        return None
    look = {k: v[k] for k, ok in (("layout", LAYOUTS), ("accent", ACCENTS)) if v.get(k) in ok}
    return {
        **look,  # a layout or colour this dashboard does not know: the default
        **_own_parts(v),
        **{
            k: v[k] for k in ("schema", "generated_at", "notice", "notice_tone", "button", "header") if k in v
        },
        **(
            {"zones": v["zones"]} if "zones" in v and _zones(v["zones"]) else {}
        ),  # a bad one is dropped, not the view
        **(
            {"find": v["find"]} if "find" in v and _find(v["find"]) else {}
        ),  # a bad one is dropped, not the view
        "blocks": blocks,
    }


_WINDOWS = os.name == "nt"
_run = subprocess.run  # module-local, so a test patches this and never the global subprocess.run


def _group_kw() -> dict:
    """Start the `view` command as the head of its own group, so a kill also reaches what it started."""
    if _WINDOWS:
        return {"creationflags": 0x00000200}  # CREATE_NEW_PROCESS_GROUP: ended as a tree (taskkill /T)
    return {"start_new_session": True}


def _taskkill_exe() -> str | None:
    try:
        from orch.safegit import taskkill_exe  # the core's one lookup: full path in the system folder
    except ImportError:
        return None
    return taskkill_exe()


def _kill_tree(p: subprocess.Popen) -> None:
    """End an add-on's `view` command and what it started; never raises. POSIX: SIGKILL to its own process
    group. Windows has no os.killpg or SIGKILL (ORCH-1796): `taskkill /T /F` while it still runs (a finished
    pid may be reused), then the command alone when taskkill is missing or failed."""
    if not _WINDOWS:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        return
    if p.poll() is not None:
        return
    exe = _taskkill_exe()
    if exe:
        try:
            _run(
                [exe, "/PID", str(p.pid), "/T", "/F"],
                check=False,
                capture_output=True,
                timeout=5,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
            )
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        if p.poll() is None:
            p.kill()
    except OSError:
        pass


def _paged(name: str, page: int) -> str:
    """The cache key of one page of an add-on's view: the bare name for page 1."""
    return name if page <= 1 else f"{name}?page={min(int(page), MAX_PAGE)}"


def place_view(v: dict) -> dict:
    """A checked view as a Home card or a ticket panel shows it: the place blocks and the notice, nothing else.
    A list row's switch and buttons are left out: a place only shows; its add-on's page is where things change."""
    out = {k: v[k] for k in ("schema", "generated_at", "notice", "notice_tone") if k in v}
    blocks = []
    for b in v["blocks"]:
        if b.get("type") not in PLACE_BLOCKS:
            continue
        if b["type"] == "list":
            b = {
                **b,
                "items": [
                    {k: x for k, x in it.items() if k not in ("toggle", "actions")} for it in b["items"]
                ],
            }
        elif b["type"] in ("board", "meter", "table"):
            rows = "rows" if b["type"] == "table" else "items"
            drop = ("toggle", "actions")
            kept = [{k: x for k, x in it.items() if k not in drop} for it in b[rows][:PLACE_ROWS]]
            more = len(b[rows]) - len(kept) + b.get("more", 0)
            b = {**b, rows: kept, **({"more": more} if more else {})}
        blocks.append(b)
    return {**out, "blocks": blocks}


def refusal(out: bytes) -> str:
    """An add-on's own sentence for why not (exit 2, `{"error": "<plain words>"}`), as one plain line; "" without."""
    try:
        said = json.loads(out)["error"]
    except (ValueError, KeyError, TypeError):
        return ""
    if not isinstance(said, str):
        return ""
    said = " ".join("".join(c if c.isprintable() else " " for c in said).split())
    return said if len(said) <= REFUSAL_MAX else said[: REFUSAL_MAX - 1] + "…"


class ViewPuller:
    """One per server. `pull(name[, page])` -> {"state": "ok"|"stale"|"error", "view", "as_of", "message"}.
    ORCH-3614: page k > 1 of a list the add-on keeps is its own view (`orch <name> view --json --page k`), held apart
    from page 1 (key `<name>?page=k`); page 1 runs the plain command, so an add-on without `--page` never sees it."""

    def __init__(self, root: Path, orch_bin: str | None, timeout: float = TIMEOUT):
        self.root, self.orch_bin, self.timeout = root, orch_bin, timeout
        self.last: dict[str, dict] = {}
        self.inflight: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.cmds: dict[
            str, tuple[str, list[str]]
        ] = {}  # a place's key -> (add-on, args after `orch <name>`)
        self.gen = 0  # counts the actions (forget): a pull begun before the last one may show the old state
        self.page_seen: float | None = None  # when a page last asked for its state (time.monotonic)

    def _run(self, name: str, page: int = 1, argv: list[str] | None = None):
        if not self.orch_bin:
            return None, "The orch command was not found."
        env = _child_env({**os.environ, "ORCH_ROOT": str(self.root), "ORCH_ADDON": name}, self.orch_bin)
        more = ["--page", str(page)] if page > 1 else []  # ORCH-3614: page 1 is the plain command
        try:  # own session: on timeout or too much output the whole process group is killed
            p = subprocess.Popen(
                [*_argv0(self.orch_bin), name, *(argv or ["view", "--json", *more])],
                cwd=self.root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                **_group_kw(),
            )
        except OSError:
            return None, "The orch command could not be started."
        chunks: list[bytes] = []
        state = {"n": 0, "big": False}

        def kill():
            _kill_tree(p)

        def read():  # hard cap while reading, not after
            while True:
                data = p.stdout.read1(65536)
                if not data:
                    return
                state["n"] += len(data)
                if state["n"] > MAX_BYTES:
                    state["big"] = True
                    kill()
                    return
                chunks.append(data)

        t = threading.Thread(target=read, daemon=True)
        t.start()
        t.join(self.timeout)
        timed_out = t.is_alive()
        if timed_out:
            kill()
        kill()  # also catches children that outlive the add-on process
        t.join(1)
        p.wait()
        p.stdout.close()
        if state["big"]:
            return None, "The answer was too large."
        if timed_out:
            return None, "It took too long to answer."
        if p.returncode != 0:
            # ORCH-6918: a Home card or a ticket panel shows the add-on's own reason
            said = refusal(b"".join(chunks)) if argv and p.returncode == 2 else ""
            return None, said or "It could not be read right now."
        try:
            view = check_view(json.loads(b"".join(chunks)))
        except ValueError:
            view = None
        if view and argv:
            view = place_view(view)
        return (view, "") if view else (None, "The answer was not in the expected form.")

    def pull(self, name: str, page: int = 1) -> dict:
        """The view for a page. A good view younger than VIEW_FRESH is served as it is; one younger than VIEW_KEEP
        is served at once while one pull renews it in the background (ORCH-3584: every open started `orch <name>
        view`, 1.5 s for Automation even on a second open). An action forgets them all (forget).
        `old`: served older than VIEW_FRESH while it is renewed, so the page asks again soon instead of showing it
        until its next look 15 s later."""
        name = _paged(name, page)
        with self.lock:
            old = self.last.get(name)
            age = time.time() - old["fetched"] if old else None
        if old and age < VIEW_KEEP:
            if age >= VIEW_FRESH:
                self._renew(name)
            now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            out = {"state": "ok", "view": old["view"], "as_of": old["view"]["generated_at"], "checked": now}
            # a newer one is on its way
            return {**out, "renewing": True, "old": True} if age >= VIEW_FRESH else out
        return self._pull_shared(name)

    def pull_place(self, key: str, name: str, argv: list[str]) -> dict:
        """A Home card or a ticket panel (ORCH-4320): `orch <name> <argv>`, served like a view under `key`."""
        with self.lock:
            self.cmds.pop(key, None)
            self.cmds[key] = (name, list(argv))  # last asked last: the oldest asked are dropped first
            for k in list(self.cmds)[: max(0, len(self.cmds) - MAX_PLACES_KEPT)]:
                self.cmds.pop(k, None)
                self.last.pop(k, None)
        return self.pull(key)

    def _renew(self, name: str) -> None:
        """One background pull (none while one is in flight for this add-on); it ends after that one pull."""
        with self.lock:
            if name in self.inflight:
                return
        threading.Thread(target=self._pull_shared, args=(name,), daemon=True).start()

    def forget(self) -> None:
        """An action may change what any view says: the next open pulls again (the old view stays the fallback)."""
        with self.lock:
            self.gen += 1
            for old in self.last.values():
                old["fetched"] = 0.0

    def _pull_shared(self, name: str) -> dict:
        """One pull per add-on at a time: concurrent callers wait for the one in flight and share its result.
        A pull begun before the last action may have read the old state (a reload right after Pin showed the file
        unpinned on a busy CI runner): a caller waits for it to end and then pulls once more instead."""
        for _ in range(2):
            with self.lock:
                flight = self.inflight.get(name)
                mine = flight is None
                if mine:
                    flight = self.inflight[name] = {
                        "done": threading.Event(),
                        "result": None,
                        "gen": self.gen,
                    }
                gen = self.gen
            if mine:
                break
            flight["done"].wait(self.timeout + 5)
            if flight["gen"] == gen or not flight["done"].is_set():
                return flight["result"] or self._cached(name)
        else:  # still behind after a second wait (actions keep coming): its answer is the best there is
            return flight["result"] or self._cached(name)
        try:
            flight["result"] = self._pull(name, flight["gen"])
        finally:
            with self.lock:
                self.inflight.pop(name, None)
            flight["done"].set()
        return flight["result"]

    def _cached(self, name: str) -> dict:
        with self.lock:
            old = self.last.get(name)
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        if old:
            return {
                "state": "stale",
                "view": old["view"],
                "as_of": old["view"]["generated_at"],
                "checked": now,
                "message": "It took too long to answer.",
            }
        return {
            "state": "error",
            "view": None,
            "as_of": None,
            "checked": now,
            "message": "It took too long to answer.",
        }

    def _pull(self, name: str, gen: int | None = None) -> dict:
        with self.lock:
            cmd = self.cmds.get(name)
        if cmd:
            view, why = self._run(cmd[0], 1, cmd[1])
        elif (
            "#" in name
        ):  # a place dropped from the kept ones while it was read: never `orch <name#...> view`
            view, why = None, "It could not be read right now."
        else:
            addon, _, page = name.partition("?page=")
            view, why = self._run(addon, int(page or 1))
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.lock:
            if view:
                # begun before an action that came during it: kept only as the fallback, the next open pulls again
                fresh = gen is None or gen == self.gen
                self.last[name] = {"view": view, "fetched": time.time() if fresh else 0.0}
                paged = [k for k in self.last if "?page=" in k]
                for k in sorted(paged, key=lambda k: self.last[k]["fetched"])[
                    : max(0, len(paged) - MAX_PAGED_KEPT)
                ]:
                    del self.last[k]  # a page number is free to ask for: keep only the newest pages
                return {"state": "ok", "view": view, "as_of": view["generated_at"], "checked": now}
            old = self.last.get(name)
        if old:
            return {
                "state": "stale",
                "view": old["view"],
                "as_of": old["view"]["generated_at"],
                "checked": now,
                "message": why,
            }
        return {"state": "error", "view": None, "as_of": None, "checked": now, "message": why}
