"""Credit reader for the spend log the API credit scripts write: one JSON line per call, `{"t", "account", "usd"}`.

orch's own helper runs on an API key write the same lines with an `"id"` (one per helper step, keystart.py): the
last line of an id counts, so a step is counted once, and `"usd": null` means its spend is unknown (written before
the step, replaced by the reported dollars after it). Unknown steps are never counted as 0: the note says how many.
A step whose run still holds its ticket is not unknown yet: it is still working (ALTY-59).

Source: `{"reader": "spend-log", "path": "<file>", "name": "<account name in the log>", "unnamed": true}`. `unnamed`:
lines without an account name count for this account too (the credit script's own default). A time without a zone is
this computer's time (the scripts write `time.strftime`). Read only; the file holds no key. Usage counts what the log
says since the start of the limit's period; the provider's own figure may differ
(marked as estimated).
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import CreditUse

# Past this size a log is read from shortly before the period start only (the lines are written in time order),
# never as a whole: the file is never rotated, and every decide/ask reads it several times (ORCH-3852).
TAIL_FROM = 4 * 1024 * 1024
WHOLE_MAX = 64 * 1024 * 1024  # a log read whole (a limit without a period start) is not read past this size
STEP = 64 * 1024  # halving stops when the span is this small
MARGIN = timedelta(days=2)  # a step's last line can come after later lines: start this much earlier
# One process reads the same log many times per decision: the parsed lines are kept, and only new bytes read again.
_CACHE: dict[str, dict] = {}
# The Usage page answers in threads and two of its reads can meet on the same log: one at a time reads on from the
# kept end, so new lines are never added twice (ORCH-5496).
_LOCK = threading.Lock()


def _when(text) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        t = datetime.fromisoformat(text)
    except ValueError:
        return None
    return t if t.tzinfo else t.astimezone()  # no zone: this computer's time, as the scripts write it


def _still_working(path: Path, row: dict) -> bool:
    """Is the step's run still at work? Its id is `<run>:<n>` and its run holds the ticket now (orch.runs).
    Only for orch's own log (`<workspace>/.orch/run/helper-spend.jsonl`); anything unclear: no."""
    rid, tid = row.get("id"), row.get("ticket")
    if not (isinstance(rid, str) and ":" in rid and isinstance(tid, str) and tid):
        return False
    if path.parent.name != "run" or path.parent.parent.name != ".orch":
        return False
    from orch import runs
    from orch.errors import Refused

    try:
        rec = runs.read(path.parents[2], tid)
        return (
            bool(rec)
            and rec.get("run") == rid.rsplit(":", 1)[0]
            and runs.snapshot(path.parents[2], rec=rec).held
        )
    except (
        Refused,
        OSError,
        ValueError,
        TypeError,
    ):  # a bad ticket id, a record that cannot be read: counted as before
        return False


def _parse(chunk: bytes) -> list[dict]:
    out = []
    for line in chunk.decode("utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _time_after(f, pos: int, size: int) -> tuple[int, datetime | None]:
    """The first whole line that starts after byte `pos` with a time: (its offset, its time); (size, None) if none."""
    f.seek(pos)
    if pos:
        f.readline()  # the rest of a line cut in the middle
    while True:
        at = f.tell()
        line = f.readline()
        if not line or not line.endswith(b"\n"):
            return size, None
        try:
            t = _when(json.loads(line).get("t"))
        except (ValueError, AttributeError):
            t = None
        if t is not None:
            return at, t


def _offset(f, size: int, start: datetime) -> int:
    """Where lines from `start` on begin, by halving: the log is written in time order."""
    lo, hi = 0, size
    while hi - lo > STEP:
        mid = (lo + hi) // 2
        _at, t = _time_after(f, mid, size)
        if t is not None and t < start:
            lo = mid
        else:
            hi = mid
    if not lo:
        return 0
    f.seek(lo)
    f.readline()
    return f.tell()


class _TooBig(Exception):
    pass


def _rows(path: Path, start: datetime | None) -> list[dict]:
    """The log's lines as dicts: all of them, or for a big log those from shortly before `start`. Kept per process
    and read on from where the last read ended while the file only grows."""
    with _LOCK:
        st = path.stat()
        key, size = (st.st_dev, st.st_ino), st.st_size
        want = None if start is None or size <= TAIL_FROM else start - MARGIN
        c = _CACHE.get(str(path))
        fits = (
            c is not None
            and c["key"] == key
            and c["end"] <= size
            and (c["from"] is None or (want is not None and c["from"] <= want))
        )
        with open(path, "rb") as f:
            if fits and c["end"]:  # the same file, only grown? (a file written anew in place is read again)
                f.seek(max(0, c["end"] - 64))
                fits = f.read(min(64, c["end"])) == c["seam"]
            if not fits:
                base = _offset(f, size, want) if want is not None else 0
                if want is None and size > WHOLE_MAX:
                    raise _TooBig
                f.seek(max(0, base - 64))
                seam = f.read(
                    base - max(0, base - 64)
                )  # the bytes before the start, to see a rewrite next time
                c = {"key": key, "from": want if base else None, "end": base, "rows": [], "seam": seam}
            f.seek(c["end"])
            chunk = f.read(size - c["end"])
        whole = chunk.rfind(b"\n") + 1
        c["rows"].extend(_parse(chunk[:whole]))
        c["end"] += whole
        if whole:
            c["seam"] = (c["seam"] + chunk[:whole])[-64:]
        _CACHE[str(path)] = c
        # a last line without its line end is counted now and read again next time (it may still be being written)
        return c["rows"] + _parse(chunk[whole:]) if chunk[whole:].strip() else c["rows"]


def read(source: dict, since: str | None) -> CreditUse:
    path = Path(str(source.get("path") or "")).expanduser()
    name = source.get("name")
    unnamed = source.get("unnamed") is True
    if not source.get("path") or not path.is_file():
        return CreditUse(spent=None, since=since, note="The spend log is not there.")
    start = _when(since)
    try:
        lines = _rows(path, start)
    except _TooBig:
        return CreditUse(spent=None, since=since, note="The spend log is too big to read whole.")
    except OSError:
        return CreditUse(spent=None, since=since, note="The spend log could not be read.")
    rows, by_id = [], {}
    for row in lines:
        acct = row.get("account")
        if name is not None and acct != name and not (acct is None and unnamed):
            continue
        rid = row.get("id")
        if isinstance(rid, str) and rid:
            by_id[rid] = row  # the last line of a step counts
        else:
            rows.append(row)
    total, last, unknown = 0.0, None, 0
    for row in rows + list(by_id.values()):
        usd, t = row.get("usd"), _when(row.get("t"))
        if t is None or (start and t < start):
            continue
        if usd is None and isinstance(row.get("id"), str):
            unknown += 0 if _still_working(path, row) else 1
            continue
        if not isinstance(usd, (int, float)) or isinstance(usd, bool):
            continue
        total += float(usd)
        last = t if last is None or t > last else last
    as_of = last.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if last else None
    note = None
    if unknown:
        note = f"{unknown} helper step{'s' if unknown != 1 else ''} did not report {'their' if unknown != 1 else 'its'} spend (unknown)"
    if unknown and last is None:  # nothing known in dollars: unknown, never 0
        return CreditUse(spent=None, since=since, estimated=True, note=note)
    return CreditUse(spent=round(total, 4), since=since, as_of=as_of, estimated=True, note=note)
