"""ORCH-4002: what a picture says about itself (time taken, camera, place), read from its Exif block.

Owner, 11 Dec (ORCH-3997, ORCH-3998): metadata of files is kept and shown. The Inbox shows it under each item
("Taken 9 Dec 14:02 · iPhone 17 · 47.3769, 8.5417"). This module only reads: the file stays byte for byte.

Works for JPEG and HEIC/HEIF/AVIF (both carry a TIFF block after "Exif\\0\\0"). Read only, bounded (at most
`SCAN` bytes, at most `ENTRIES` entries per directory); anything odd gives no field rather than an error. The
place is two numbers (latitude, longitude): orch never asks an outside service for a place name.
"""

from __future__ import annotations

import json
import os
import re
import struct
from pathlib import Path

SCAN = 32 * 1024 * 1024  # never read more than this of one file (the Inbox allows 25 MB)
ENTRIES = 512  # entries per directory: more is not a picture's Exif block
TRIES = 8  # "Exif" markers looked at before giving up
TEXT_MAX = 64
CACHE = ".meta.json"  # beside the item's files: a name the Inbox never lists or serves (it starts with a dot)
_EXIF = b"Exif\x00\x00"
_DATE = re.compile(r"^(\d{4}):(\d{2}):(\d{2}) (\d{2}):(\d{2})(?::(\d{2}))?")
_OFFSET = re.compile(r"^[+-]\d{2}:\d{2}$")

# tags (TIFF 6.0 / Exif 2.3)
MAKE, MODEL, EXIF_IFD, GPS_IFD = 0x010F, 0x0110, 0x8769, 0x8825
TAKEN, TAKEN_OFFSET, DIGITIZED = 0x9003, 0x9011, 0x9004
LAT_REF, LAT, LON_REF, LON = 1, 2, 3, 4
_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}


def _tiff(data: bytes) -> tuple[bytes, str] | None:
    """The TIFF block after the first "Exif\\0\\0" with a valid header, and its byte order."""
    pos = 0
    for _ in range(TRIES):  # a file full of "Exif" markers costs a few looks, never one copy per marker
        i = data.find(_EXIF, pos)
        if i < 0:
            return None
        start = i + len(_EXIF)
        head = data[start : start + 4]  # looked at in place: only a real header is copied out
        if head == b"II*\x00":
            return data[start:], "<"
        if head == b"MM\x00*":
            return data[start:], ">"
        pos = i + 1
    return None


def _ifd(t: bytes, bo: str, off: int) -> dict[int, tuple[int, int, bytes]]:
    """One directory: {tag: (type, count, raw value bytes)}. Empty when it does not fit."""
    out: dict[int, tuple[int, int, bytes]] = {}
    if off <= 0 or off + 2 > len(t):
        return out
    (n,) = struct.unpack_from(bo + "H", t, off)
    if n > ENTRIES or off + 2 + 12 * n > len(t):
        return out
    for k in range(n):
        tag, typ, cnt = struct.unpack_from(bo + "HHI", t, off + 2 + 12 * k)
        size = _SIZE.get(typ, 0) * cnt
        if not size or size > 4096:
            continue
        at = off + 2 + 12 * k + 8
        if size > 4:
            (at,) = struct.unpack_from(bo + "I", t, at)
        if at + size <= len(t):
            out[tag] = (typ, cnt, t[at : at + size])
    return out


def _text(v: tuple[int, int, bytes] | None) -> str:
    if not v or v[0] != 2:
        return ""
    s = v[2].split(b"\x00", 1)[0].decode("ascii", "replace")
    return " ".join("".join(c for c in s if c.isprintable()).split())[:TEXT_MAX]


def _num(v: tuple[int, int, bytes] | None, bo: str) -> int | None:
    if not v:
        return None
    typ, _, raw = v
    if typ == 3:
        return struct.unpack_from(bo + "H", raw)[0]
    if typ == 4:
        return struct.unpack_from(bo + "I", raw)[0]
    return None


def _degrees(v: tuple[int, int, bytes] | None, bo: str) -> float | None:
    """Three rationals (degrees, minutes, seconds) as one number."""
    if not v or v[0] != 5 or v[1] < 3:
        return None
    parts = []
    for k in range(3):
        a, b = struct.unpack_from(bo + "II", v[2], 8 * k)
        if b == 0:
            return None
        parts.append(a / b)
    d = parts[0] + parts[1] / 60 + parts[2] / 3600
    return d if 0 <= d <= 180 else None


def _when(v: tuple[int, int, bytes] | None, off: str) -> str:
    """ "2026:12:09 14:02:11" -> "2026-12-09T14:02:11" (+ "+01:00" when the picture says its zone). The time
    is the camera's own clock: shown as it is, never moved to another zone."""
    m = _DATE.match(_text(v))
    if not m:
        return ""
    y, mo, d, hh, mi, ss = m.groups()
    if not (1 <= int(mo) <= 12 and 1 <= int(d) <= 31 and int(hh) < 24 and int(mi) < 60) or y == "0000":
        return ""
    return f"{y}-{mo}-{d}T{hh}:{mi}:{ss or '00'}" + (off if _OFFSET.match(off) else "")


def read(data: bytes) -> dict:
    """{taken?, camera?, place?: {lat, lon}} from a picture's bytes; {} when it has no Exif block."""
    got = _tiff(data[:SCAN])
    if not got:
        return {}
    t, bo = got
    try:
        (first,) = struct.unpack_from(bo + "I", t, 4)
        top = _ifd(t, bo, first)
        exif = _ifd(t, bo, _num(top.get(EXIF_IFD), bo) or 0)
        gps = _ifd(t, bo, _num(top.get(GPS_IFD), bo) or 0)
    except struct.error:
        return {}
    out: dict = {}
    taken = _when(exif.get(TAKEN) or exif.get(DIGITIZED), _text(exif.get(TAKEN_OFFSET)))
    if taken:
        out["taken"] = taken
    make, model = _text(top.get(MAKE)), _text(top.get(MODEL))
    same = model.casefold().startswith(make.casefold())
    camera = model if same else " ".join(x for x in (make, model) if x)
    if camera:
        out["camera"] = camera[:TEXT_MAX]
    try:
        lat, lon = _degrees(gps.get(LAT), bo), _degrees(gps.get(LON), bo)
    except struct.error:
        lat = lon = None
    if lat is not None and lon is not None and lat <= 90 and (lat, lon) != (0.0, 0.0):
        if _text(gps.get(LAT_REF)).upper() == "S":
            lat = -lat
        if _text(gps.get(LON_REF)).upper() == "W":
            lon = -lon
        out["place"] = {"lat": round(lat, 4), "lon": round(lon, 4)}
    return out


def of_file(path: Path) -> dict:
    """read() for one file, never more than SCAN bytes, {} when it cannot be read."""
    try:
        with open(path, "rb") as f:
            return read(f.read(SCAN))
    except OSError:
        return {}


def cached(folder: Path, name: str, size: int) -> dict:
    """read() of `folder/name`, kept in `folder/.meta.json` by name and size, so a list does not read every
    picture each time. A cache that cannot be written only costs the next read."""
    cache = folder / CACHE
    have: dict = {}
    if cache.is_file() and not cache.is_symlink():
        try:
            have = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            have = {}
    if not isinstance(have, dict):
        have = {}
    row = have.get(name)
    if isinstance(row, dict) and row.get("size") == size and isinstance(row.get("meta"), dict):
        return row["meta"]
    p = folder / name
    meta = of_file(p) if p.is_file() and not p.is_symlink() else {}
    have[name] = {"size": size, "meta": meta}
    # whole or not at all: two lists at once never leave half a file (a stored name never starts with a dot)
    try:
        if not cache.is_symlink():
            tmp = folder / f".meta.{os.getpid()}.tmp"
            tmp.write_text(json.dumps(have), encoding="utf-8")
            os.replace(tmp, cache)
    except OSError:
        pass
    return meta
