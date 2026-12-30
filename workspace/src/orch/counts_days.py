"""Daily counts of old runs (#6658; contracts/counts.md, `day_file`). The daily clean-up folds a run into
.orch/record/counts/<day>.json (the UTC day it started) before its run file goes, and `orch record counts`
reads these days with the run files still there: the same answer before and after. A run is in a day once,
under its id: folding it again replaces it, and a run whose file is still there is read from that file.

`may_go` says whose run file may go: only what no page and no report reads any more.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from orch import record

SCHEMA = "orch.counts-day/1"
CLOSED = ("done", "dropped")
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_OF = ("kind", "name", "source", "action", "version")
_RESULTS = ("ok", "failed", "refused", "unknown")


def _rel(day: str) -> tuple[str, str]:
    return ("counts", f"{day}.json")


# ---------------------------------------------------------------- which run files may go


def may_go(root: Path, clean: Callable) -> Callable[[str, record.ReadResult], bool]:
    """(run, its read) -> its run file may go once it is folded: read without any problem (`clean`), of one
    ticket that is done, dropped or gone, that no add-on reads the record of (manifest `reads_record`, also
    while it is off), and no key use in it (the ticket page lists those)."""
    readers: list[frozenset] = []

    def check(run: str, read: record.ReadResult) -> bool:
        lines = read.value or []
        if not lines or not clean(run, read) or any(e.get("kind") == "key.use" for e in lines):
            return False
        of = {e.get("ticket") for e in lines}
        if len(of) != 1:
            return False
        try:
            if not readers:
                readers.append(_readers(root))
            return _ticket_over(root, of.pop(), readers[0])
        except Exception:  # noqa: BLE001 - what cannot be told keeps the run file
            return False

    return check


def _readers(root: Path) -> frozenset[str]:
    from orch import addons

    known = {**addons.bundled_manifests(), **addons.discover(), **addons.active_manifests(root)}
    return frozenset(n for n, m in known.items() if m.get("reads_record") is True)


def _ticket_over(root: Path, tid: str, readers: frozenset[str]) -> bool:
    from orch import tickets

    if not tickets.ticket_path(root, tid).exists():
        return True
    t = tickets.load(root, tid)
    return t.get("status") in CLOSED and not readers & set(t.get("ext") or {})


# ---------------------------------------------------------------- fold


def _row(model: dict, first: str) -> dict:
    """One run as its day keeps it: what the counts need, equal uses in one line with their number."""
    used: dict[tuple, dict] = {}
    for u in model["uses"]:
        key = (*(u.get(k) for k in _OF), u["result"])
        line = used.setdefault(
            key,
            dict(zip((*_OF, "result"), key, strict=True)) | {"uses": 0, "first": u["at"], "last": u["at"]},
        )
        line["uses"] += 1
        line["first"], line["last"] = min(line["first"], u["at"]), max(line["last"], u["at"])
    return {
        "run": model["run"],
        "ticket": model["ticket"],
        "sees": model["sees"],
        "partial": model["partial"],
        "first": first,
        "used": list(used.values()),
    }


def _items(rows: list[dict]) -> list[dict]:
    """The day's totals per thing used."""
    out: dict[tuple, dict] = {}
    for r in rows:
        for u in r["used"]:
            key = tuple(u[k] for k in _OF)
            it = out.setdefault(
                key, dict(zip(_OF, key, strict=True)) | dict.fromkeys(("uses", *_RESULTS), 0) | {"runs": []}
            )
            it["uses"] += u["uses"]
            it[u["result"]] += u["uses"]
            if r["run"] not in it["runs"]:
                it["runs"].append(r["run"])
    return [out[k] for k in sorted(out, key=lambda k: tuple(x or "" for x in k))]


def fold(root: Path, model: dict, first: str) -> None:
    """Put one run (cli_record.run_model) into its day. A day file that is not one orch wrote raises
    (RecordTampered): the run file then stays."""
    day = first[:10]
    with record._lock(root, "r_counts_fold"):  # two clean-ups at once never lose each other's run
        try:
            rows = _load(root, day)
        except record.RecordUnavailable as e:
            if e.reason != "missing":
                raise
            rows = []
        rows = [r for r in rows if r["run"] != model["run"]] + [_row(model, first)]
        rows.sort(key=lambda r: (r["first"], r["run"]))
        doc = {"schema": SCHEMA, "day": day, "runs": rows, "items": _items(rows)}
        record._write_new(root, _rel(day), (json.dumps(doc, separators=(",", ":")) + "\n").encode())


# ---------------------------------------------------------------- read


def _load(root: Path, day: str) -> list[dict]:
    """The runs of one day; raises RecordUnavailable, or RecordTampered for anything orch did not write."""
    doc = record._read_json(root, _rel(day))
    try:
        ok = doc["schema"] == SCHEMA and doc["day"] == day and all(_row_ok(r, day) for r in doc["runs"])
    except (KeyError, TypeError, AttributeError):
        ok = False
    if not ok:
        raise record.RecordTampered("content")
    return doc["runs"]


def _row_ok(r: dict, day: str) -> bool:
    return (
        isinstance(r["run"], str)
        and isinstance(r["ticket"], str)
        and isinstance(r["partial"], bool)
        and isinstance(r["sees"], list)
        and r["first"][:10] == day
        and all(
            all(isinstance(u[k], str) for k in ("kind", "name", "source", "first", "last"))
            and all(u[k] is None or isinstance(u[k], str) for k in ("action", "version"))
            and u["result"] in _RESULTS
            and type(u["uses"]) is int
            and u["uses"] > 0
            for u in r["used"]
        )
    )


def _model(r: dict) -> dict:
    """A kept run as cli_record.run_model gives it: one use each, the first and the last at their time."""
    uses = []
    for u in r["used"]:
        one = {k: u[k] for k in (*_OF, "result")}
        uses += [one | {"at": u["first"]}] + [one | {"at": u["last"]} for _ in range(u["uses"] - 1)]
    return {
        "run": r["run"],
        "complete": True,
        "ticket": r["ticket"],
        "day": r["first"][:10],
        "sees": list(r["sees"]),
        "partial": r["partial"],
        "uses": uses,
        "first": r["first"],
    }


def read(root: Path, day_from: str, day_to: str, there: list[str], ticket: str | None) -> tuple[list, list]:
    """(models of the folded runs from day_from to day_to, the reads that failed). `there`: runs whose file is
    still there, left out. The oldest day outside the window gives only its first time and day ("since")."""
    try:
        names = record._entries(root, ("counts",))
    except record.RecordUnavailable as e:
        return [], [] if e.reason == "missing" else [record._report(root, e, "folder", None, "reader")]
    except record.RecordTampered as e:
        return [], [record._report(root, e, "folder", None, "reader")]
    days = sorted(n[:-5] for n in names if n.endswith(".json") and _DAY.fullmatch(n[:-5]))
    skip, models, failed = set(there), [], []
    for n, day in enumerate(days):
        inside = day_from <= day <= day_to
        if not inside and n:
            continue
        try:
            rows = _load(root, day)
        except (record.RecordTampered, record.RecordUnavailable) as e:
            failed.append(record._report(root, e, "folder", None, "reader"))
            continue
        rows = [r for r in rows if r["run"] not in skip and ticket in (None, r["ticket"])]
        models += [_model(r) if inside else {"first": r["first"], "day": day} for r in rows]
    return models, failed
